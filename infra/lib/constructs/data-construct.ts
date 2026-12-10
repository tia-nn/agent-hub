import { RemovalPolicy } from "aws-cdk-lib";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import { Construct } from "constructs";

export interface DataConstructProps {
  /** DynamoDB テーブル名（既定: agent-hub-items） */
  readonly tableName?: string;
}

/**
 * Artifacts / Memory 履歴 / 個別 PWA データを格納するシングルテーブル定義。
 */
export class DataConstruct extends Construct {
  public readonly table: dynamodb.Table;

  constructor(scope: Construct, id: string, props: DataConstructProps = {}) {
    super(scope, id);

    this.table = new dynamodb.Table(this, "ItemsTable", {
      tableName: props.tableName ?? "agent-hub-items",
      partitionKey: { name: "PK", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "SK", type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      // Memory 更新履歴（VER#）を退避から約 90 日後に自動整理する
      timeToLiveAttribute: "ttl",
      // 個人データの誤削除を防ぐためスタック削除時もテーブルを保持する
      removalPolicy: RemovalPolicy.RETAIN,
    });

    // 最新アイテム（SK = META）のみに GSI1PK/GSI1SK を付与する疎インデックス
    this.table.addGlobalSecondaryIndex({
      indexName: "GSI1",
      partitionKey: { name: "GSI1PK", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "GSI1SK", type: dynamodb.AttributeType.STRING },
      projectionType: dynamodb.ProjectionType.ALL,
    });
  }
}
