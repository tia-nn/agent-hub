import * as path from "path";
import { Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import * as scheduler from "aws-cdk-lib/aws-scheduler";
import { Construct } from "constructs";

const APP_SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{0,63}$/;
const RESERVED_APP_SLUGS = new Set(["hub"]);
const SCHEDULE_NAME_PATTERN = /^[0-9a-zA-Z._-]{1,64}$/;
const SCHEDULE_EXPRESSION_PATTERN = /^(cron|rate|at)\(.+\)$/;
const MAX_SCHEDULE_INPUT_BYTES = 16 * 1024;
const PROBE_OPTION_ONLY_KEYS = new Set([
  "job_id",
  "user_agent",
  "per_target_timeout_seconds",
]);
const DEFAULT_SCHEDULE_NAME = "agent-hub-batch-probe";
const DEFAULT_SCHEDULE_EXPRESSION = "cron(30 5 * * ? *)";
const DEFAULT_MAXIMUM_RETRY_ATTEMPTS = 0;
const DEFAULT_MAXIMUM_EVENT_AGE_SECONDS = 300;

export interface BatchConstructProps {
  readonly table: dynamodb.ITable;
  /** EventBridge Scheduler のスケジュール名（既定: agent-hub-batch-probe） */
  readonly scheduleName?: string;
  /** EventBridge Scheduler のスケジュール式（既定: cron(30 5 * * ? *)） */
  readonly scheduleExpression?: string;
  /** スケジュール有効化フラグ（既定: false = DISABLED） */
  readonly scheduleEnabled?: boolean;
  /** スケジュール起動時に Lambda へ渡す入力ペイロード */
  readonly scheduleInput?: Record<string, unknown>;
  /** 実行結果を DynamoDB アプリレコードへ保存する際の app_slug（未指定時は保存無効） */
  readonly resultAppSlug?: string;
}

/**
 * 汎用バッチプローブ Lambda と EventBridge Scheduler（既定 DISABLED）構成。
 */
export class BatchConstruct extends Construct {
  public readonly batchFunction: lambda.Function;
  public readonly schedule: scheduler.CfnSchedule;
  public readonly scheduleName: string;
  public readonly scheduleEnabled: boolean;
  public readonly scheduleState: "ENABLED" | "DISABLED";
  public readonly schedulerRole: iam.Role;

  constructor(scope: Construct, id: string, props: BatchConstructProps) {
    super(scope, id);

    if (props.resultAppSlug !== undefined) {
      if (!APP_SLUG_PATTERN.test(props.resultAppSlug)) {
        throw new Error(
          `resultAppSlug は先頭小文字英数字・以降小文字英数字とハイフンの 1〜64 文字で指定してください: ${props.resultAppSlug}`
        );
      }
      if (RESERVED_APP_SLUGS.has(props.resultAppSlug)) {
        throw new Error(
          `resultAppSlug に予約スラッグ "${props.resultAppSlug}" は指定できません`
        );
      }
    }

    const scheduleName =
      props.scheduleName !== undefined
        ? props.scheduleName.trim()
        : DEFAULT_SCHEDULE_NAME;
    if (!SCHEDULE_NAME_PATTERN.test(scheduleName)) {
      throw new Error(
        `scheduleName は英数字と ._- のみ 1〜64 文字で指定してください: ${String(props.scheduleName)}`
      );
    }

    const scheduleExpression =
      props.scheduleExpression !== undefined
        ? props.scheduleExpression.trim()
        : DEFAULT_SCHEDULE_EXPRESSION;
    if (!SCHEDULE_EXPRESSION_PATTERN.test(scheduleExpression)) {
      throw new Error(
        `scheduleExpression は cron(...) / rate(...) / at(...) 形式で指定してください: ${String(props.scheduleExpression)}`
      );
    }

    this.scheduleName = scheduleName;
    this.scheduleEnabled = props.scheduleEnabled === true;
    this.scheduleState = this.scheduleEnabled ? "ENABLED" : "DISABLED";

    const scheduleInput: Record<string, unknown> = props.scheduleInput ?? {
      job_id: "scheduled-probe",
      targets: [],
    };
    const scheduleInputJson = JSON.stringify(scheduleInput);
    const scheduleInputBytes = Buffer.byteLength(scheduleInputJson, "utf8");
    if (scheduleInputBytes > MAX_SCHEDULE_INPUT_BYTES) {
      throw new Error(
        `scheduleInput の JSON サイズが上限（${MAX_SCHEDULE_INPUT_BYTES} bytes）を超えています: ${scheduleInputBytes} bytes`
      );
    }

    if (this.scheduleEnabled) {
      if ("targets" in scheduleInput) {
        const rawTargets = scheduleInput.targets;
        if (!Array.isArray(rawTargets) || rawTargets.length === 0) {
          throw new Error(
            "scheduleEnabled が true の場合、scheduleInput.targets には 1 件以上の対象を指定してください"
          );
        }
      } else {
        // 将来の別形式ペイロード（target_source 等）は妨げず、targets の指定漏れのみ防ぐ
        const keys = Object.keys(scheduleInput);
        const hasCustomPayloadKey = keys.some(
          (k) => !PROBE_OPTION_ONLY_KEYS.has(k)
        );
        if (!hasCustomPayloadKey) {
          throw new Error(
            "scheduleEnabled が true の場合、scheduleInput.targets に 1 件以上の対象を指定してください（別形式ペイロードを使う場合は対象指定キーを含めてください）"
          );
        }
      }
    }

    const backendSrcPath = path.join(__dirname, "../../../backend/src");

    // 既存 Lambda と揃えて CloudWatch Logs 保持期間を 14 日に設定する
    const batchLogGroup = new logs.LogGroup(this, "BatchFunctionLogGroup", {
      retention: logs.RetentionDays.TWO_WEEKS,
      removalPolicy: RemovalPolicy.DESTROY,
    });

    const environment = props.resultAppSlug
      ? {
          RESULT_APP_SLUG: props.resultAppSlug,
          TABLE_NAME: props.table.tableName,
        }
      : undefined;

    this.batchFunction = new lambda.Function(this, "BatchFunction", {
      runtime: lambda.Runtime.PYTHON_3_13,
      architecture: lambda.Architecture.ARM_64,
      handler: "batch_probe.lambda_handler",
      code: lambda.Code.fromAsset(backendSrcPath),
      memorySize: 512,
      timeout: Duration.minutes(5),
      logGroup: batchLogGroup,
      environment,
    });

    // resultAppSlug 指定時のみ対象アプリの PK (APP#<slug>) に対する PutItem を最小権限で許可する
    if (props.resultAppSlug) {
      this.batchFunction.addToRolePolicy(
        new iam.PolicyStatement({
          actions: ["dynamodb:PutItem"],
          resources: [props.table.tableArn],
          conditions: {
            "ForAllValues:StringEquals": {
              "dynamodb:LeadingKeys": [`APP#${props.resultAppSlug}`],
            },
          },
        })
      );
    }

    // Confused Deputy 対策として自アカウント・対象スケジュール ARN のみに AssumeRole を限定する
    const stack = Stack.of(this);
    const scheduleArn = stack.formatArn({
      service: "scheduler",
      resource: "schedule",
      resourceName: `default/${this.scheduleName}`,
    });
    this.schedulerRole = new iam.Role(this, "BatchSchedulerRole", {
      assumedBy: new iam.ServicePrincipal("scheduler.amazonaws.com", {
        conditions: {
          StringEquals: {
            "aws:SourceAccount": stack.account,
            "aws:SourceArn": scheduleArn,
          },
        },
      }),
    });
    this.schedulerRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["lambda:InvokeFunction"],
        resources: [this.batchFunction.functionArn],
      })
    );

    this.schedule = new scheduler.CfnSchedule(this, "BatchProbeSchedule", {
      name: this.scheduleName,
      scheduleExpression,
      scheduleExpressionTimezone: "Asia/Tokyo",
      state: this.scheduleState,
      flexibleTimeWindow: {
        mode: "OFF",
      },
      target: {
        arn: this.batchFunction.functionArn,
        roleArn: this.schedulerRole.roleArn,
        input: scheduleInputJson,
        retryPolicy: {
          maximumRetryAttempts: DEFAULT_MAXIMUM_RETRY_ATTEMPTS,
          maximumEventAgeInSeconds: DEFAULT_MAXIMUM_EVENT_AGE_SECONDS,
        },
      },
    });

    // Scheduler 作成時にロールの権限検証が通るよう DefaultPolicy の完了を待つ
    const schedulerDefaultPolicy =
      this.schedulerRole.node.tryFindChild("DefaultPolicy");
    if (schedulerDefaultPolicy) {
      this.schedule.node.addDependency(schedulerDefaultPolicy);
    }
  }
}
