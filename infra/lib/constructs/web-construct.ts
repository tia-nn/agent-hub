import { Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as origins from "aws-cdk-lib/aws-cloudfront-origins";
import * as s3 from "aws-cdk-lib/aws-s3";
import { Construct } from "constructs";

/**
 * 独立 PWA 群（/apps/hub/, /auth/callback/ 等）を配信する
 * S3（OAC・非公開）+ CloudFront（厳格 CSP・サブディレクトリ index.html 補完）構成。
 */
export class WebConstruct extends Construct {
  public readonly bucket: s3.Bucket;
  public readonly distribution: cloudfront.Distribution;

  constructor(scope: Construct, id: string) {
    super(scope, id);

    const region = Stack.of(this).region;

    this.bucket = new s3.Bucket(this, "WebBucket", {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.RETAIN,
    });

    // S3 OAC 構成ではサブディレクトリの index.html 自動補完が効かないため
    // Viewer Request で /apps/<slug> や /auth/callback を補完する
    const urlRewriteFn = new cloudfront.Function(this, "SubdirIndexRewriteFn", {
      runtime: cloudfront.FunctionRuntime.JS_2_0,
      comment: "サブディレクトリ URL に index.html を補完する",
      code: cloudfront.FunctionCode.fromInline(`
function handler(event) {
  var request = event.request;
  var uri = request.uri;
  if (uri === '/' || uri === '') {
    request.uri = '/apps/hub/index.html';
  } else if (uri.endsWith('/')) {
    request.uri = uri + 'index.html';
  } else if (!uri.includes('.')) {
    request.uri = uri + '/index.html';
  }
  return request;
}
`),
    });

    // 同一オリジン配下の全 PWA でインライン script を禁止し、通信先を自リージョンの API/Cognito のみに限定。
    // 画像だけは外部 CDN の商品画像等を表示するため https: を許可する（script/connect は緩めない）。
    const cspPolicy = [
      "default-src 'self'",
      "script-src 'self'",
      "style-src 'self' 'unsafe-inline'",
      "img-src 'self' data: https:",
      `connect-src 'self' https://*.execute-api.${region}.amazonaws.com https://*.auth.${region}.amazoncognito.com`,
      "object-src 'none'",
      "frame-ancestors 'none'",
      "base-uri 'self'",
    ].join("; ");

    const responseHeadersPolicy = new cloudfront.ResponseHeadersPolicy(
      this,
      "StrictCspHeadersPolicy",
      {
        comment: "独立 PWA 向け厳格 CSP およびセキュリティヘッダー",
        securityHeadersBehavior: {
          contentSecurityPolicy: {
            contentSecurityPolicy: cspPolicy,
            override: true,
          },
          contentTypeOptions: { override: true },
          frameOptions: {
            frameOption: cloudfront.HeadersFrameOption.DENY,
            override: true,
          },
          referrerPolicy: {
            referrerPolicy:
              cloudfront.HeadersReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN,
            override: true,
          },
          strictTransportSecurity: {
            accessControlMaxAge: Duration.days(365),
            includeSubdomains: true,
            override: true,
          },
        },
      }
    );

    this.distribution = new cloudfront.Distribution(this, "WebDistribution", {
      comment: "agent-hub 独立 PWA 配信用 CloudFront",
      defaultRootObject: "apps/hub/index.html",
      defaultBehavior: {
        origin: origins.S3BucketOrigin.withOriginAccessControl(this.bucket),
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED,
        responseHeadersPolicy,
        functionAssociations: [
          {
            function: urlRewriteFn,
            eventType: cloudfront.FunctionEventType.VIEWER_REQUEST,
          },
        ],
      },
    });
  }
}
