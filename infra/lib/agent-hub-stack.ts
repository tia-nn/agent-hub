import * as fs from "fs";
import * as path from "path";
import { CfnOutput, Stack, StackProps } from "aws-cdk-lib";
import * as s3deploy from "aws-cdk-lib/aws-s3-deployment";
import { Construct } from "constructs";
import { ApiConstruct } from "./constructs/api-construct";
import { AuthConstruct } from "./constructs/auth-construct";
import { DataConstruct } from "./constructs/data-construct";
import { WebConstruct } from "./constructs/web-construct";

export interface AgentHubStackProps extends StackProps {
  readonly tableName?: string;
  readonly cognitoDomainPrefix?: string;
  readonly agentTokensParamName?: string;
}

/**
 * agent-hub 個人専用クラウド基盤スタック。
 * 循環参照を避けるため Data -> Web -> Auth -> Api -> WebDeployment の一方向で組み立てる。
 */
export class AgentHubStack extends Stack {
  constructor(scope: Construct, id: string, props: AgentHubStackProps = {}) {
    super(scope, id, props);

    const data = new DataConstruct(this, "Data", {
      tableName: props.tableName,
    });

    const web = new WebConstruct(this, "Web");

    const auth = new AuthConstruct(this, "Auth", {
      distributionDomainName: web.distribution.distributionDomainName,
      cognitoDomainPrefix: props.cognitoDomainPrefix,
    });

    const api = new ApiConstruct(this, "Api", {
      table: data.table,
      userPool: auth.userPool,
      userPoolClient: auth.userPoolClient,
      distributionDomainName: web.distribution.distributionDomainName,
      webBucket: web.bucket,
      distribution: web.distribution,
      agentTokensParamName: props.agentTokensParamName,
    });

    // フロントエンド公開設定は Git に直書きせず、デプロイ時に shared/config.json として生成配備する
    const sources: s3deploy.ISource[] = [
      s3deploy.Source.jsonData("shared/config.json", {
        apiBaseUrl: api.httpApi.apiEndpoint,
        cognitoDomain: auth.cognitoDomainUrl,
        cognitoClientId: auth.userPoolClient.userPoolClientId,
        region: this.region,
      }),
    ];

    const webDir = path.join(__dirname, "../../web");
    if (fs.existsSync(webDir)) {
      sources.unshift(s3deploy.Source.asset(webDir));
    }

    // アプリシェル更新を即反映させるため no-cache を付与し、
    // 別 Private リポジトリから個別デプロイした /apps/<slug>/ を消さないよう prune: false とする
    new s3deploy.BucketDeployment(this, "WebDeployment", {
      destinationBucket: web.bucket,
      sources,
      distribution: web.distribution,
      distributionPaths: ["/*"],
      cacheControl: [s3deploy.CacheControl.noCache()],
      prune: false,
    });

    new CfnOutput(this, "CloudFrontUrl", {
      value: `https://${web.distribution.distributionDomainName}`,
      description: "独立 PWA 配信ベース URL",
    });
    new CfnOutput(this, "WebBucketName", {
      value: web.bucket.bucketName,
      description: "独立 PWA 配信用 S3 バケット名（個別 s3 sync デプロイ用）",
    });
    new CfnOutput(this, "DistributionId", {
      value: web.distribution.distributionId,
      description: "CloudFront Distribution ID（個別 Invalidation 用）",
    });
    new CfnOutput(this, "ApiBaseUrl", {
      value: api.httpApi.apiEndpoint,
      description: "API Gateway HTTP API ベース URL",
    });
    new CfnOutput(this, "UserPoolId", {
      value: auth.userPool.userPoolId,
      description: "Cognito User Pool ID",
    });
    new CfnOutput(this, "UserPoolClientId", {
      value: auth.userPoolClient.userPoolClientId,
      description: "Cognito PKCE クライアント ID",
    });
    new CfnOutput(this, "CognitoDomain", {
      value: auth.cognitoDomainUrl,
      description: "Cognito 認証ドメイン URL",
    });
    new CfnOutput(this, "TableName", {
      value: data.table.tableName,
      description: "DynamoDB テーブル名",
    });
    new CfnOutput(this, "AgentTokensParamName", {
      value: api.agentTokensParamName,
      description: "エージェントトークン用 SSM パラメータ名",
    });
  }
}
