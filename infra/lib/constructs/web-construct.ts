import { Duration, Fn, RemovalPolicy, Stack } from "aws-cdk-lib";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as origins from "aws-cdk-lib/aws-cloudfront-origins";
import * as s3 from "aws-cdk-lib/aws-s3";
import { Construct } from "constructs";

export interface WebConstructProps {
  /** CloudFront Signed Cookies 検証用の公開鍵 PEM（指定時のみ /apps/* を認証必須にする） */
  readonly cloudfrontPublicKeyPem?: string;
}

/**
 * 独立 PWA 群（/apps/hub/, /auth/login/, /auth/callback/ 等）を配信する
 * S3（OAC・非公開）+ CloudFront（厳格 CSP・サブディレクトリ index.html 補完・Signed Cookies 保護）構成。
 */
export class WebConstruct extends Construct {
  public readonly bucket: s3.Bucket;
  public readonly distribution: cloudfront.Distribution;
  public readonly publicKey?: cloudfront.PublicKey;
  public readonly keyGroup?: cloudfront.KeyGroup;
  public readonly cloudfrontAuthEnabled: boolean;

  constructor(scope: Construct, id: string, props: WebConstructProps = {}) {
    super(scope, id);

    const region = Stack.of(this).region;
    const trimmedPem = props.cloudfrontPublicKeyPem?.trim();
    this.cloudfrontAuthEnabled = Boolean(trimmedPem);

    this.bucket = new s3.Bucket(this, "WebBucket", {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.RETAIN,
    });

    const s3Origin = origins.S3BucketOrigin.withOriginAccessControl(this.bucket);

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

    if (trimmedPem) {
      this.publicKey = new cloudfront.PublicKey(this, "AppsSigningPublicKey", {
        comment: "agent-hub /apps/* Signed Cookies 検証用公開鍵",
        encodedKey: trimmedPem,
      });

      this.keyGroup = new cloudfront.KeyGroup(this, "AppsSigningKeyGroup", {
        comment: "agent-hub /apps/* Signed Cookies Trusted Key Group",
        items: [this.publicKey],
      });

      // 公開 Behavior（defaultBehavior）からは /auth/* と /shared/* のみを許可し、
      // ルート / は認証必須の /apps/hub/ へリダイレクトする（公開 Behavior 経由の /apps/* 素通しを防ぐ）
      const publicUrlRewriteFn = new cloudfront.Function(
        this,
        "PublicSubdirIndexRewriteFn",
        {
          runtime: cloudfront.FunctionRuntime.JS_2_0,
          comment: "公開パス(/auth/*, /shared/*)の index.html 補完とルートリダイレクト",
          code: cloudfront.FunctionCode.fromInline(`
function handler(event) {
  var request = event.request;
  var uri = request.uri;
  if (uri === '/' || uri === '') {
    return {
      statusCode: 302,
      statusDescription: 'Found',
      headers: {
        location: { value: '/apps/hub/' },
        'cache-control': { value: 'no-store' }
      }
    };
  }
  if (
    uri.includes('..') ||
    uri.includes('//') ||
    uri.includes('\\\\') ||
    /%2e|%2f|%5c/i.test(uri) ||
    (!uri.startsWith('/auth/') && !uri.startsWith('/shared/'))
  ) {
    return {
      statusCode: 404,
      statusDescription: 'Not Found',
      headers: {
        'content-type': { value: 'text/plain; charset=utf-8' },
        'cache-control': { value: 'no-store' }
      },
      body: 'Not Found'
    };
  }
  if (uri.endsWith('/')) {
    request.uri = uri + 'index.html';
  } else if (!uri.includes('.')) {
    request.uri = uri + '/index.html';
  }
  return request;
}
`),
        }
      );

      // /apps/* は CloudFront の TrustedKeyGroup 検証通過後に index.html を補完する
      const appsUrlRewriteFn = new cloudfront.Function(
        this,
        "AppsSubdirIndexRewriteFn",
        {
          runtime: cloudfront.FunctionRuntime.JS_2_0,
          comment: "保護対象 /apps/* のサブディレクトリ URL に index.html を補完する",
          code: cloudfront.FunctionCode.fromInline(`
function handler(event) {
  var request = event.request;
  var uri = request.uri;
  if (
    uri.includes('..') ||
    uri.includes('//') ||
    uri.includes('\\\\') ||
    /%2e|%2f|%5c/i.test(uri)
  ) {
    return {
      statusCode: 404,
      statusDescription: 'Not Found',
      headers: {
        'content-type': { value: 'text/plain; charset=utf-8' },
        'cache-control': { value: 'no-store' }
      },
      body: 'Not Found'
    };
  }
  if (uri.endsWith('/')) {
    request.uri = uri + 'index.html';
  } else if (!uri.includes('.')) {
    request.uri = uri + '/index.html';
  }
  return request;
}
`),
        }
      );

      this.distribution = new cloudfront.Distribution(this, "WebDistribution", {
        comment: "agent-hub 独立 PWA 配信用 CloudFront（/apps/* Signed Cookies 保護）",
        defaultBehavior: {
          origin: s3Origin,
          viewerProtocolPolicy:
            cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
          cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED,
          responseHeadersPolicy,
          functionAssociations: [
            {
              function: publicUrlRewriteFn,
              eventType: cloudfront.FunctionEventType.VIEWER_REQUEST,
            },
          ],
        },
        additionalBehaviors: {
          "/apps/*": {
            origin: s3Origin,
            viewerProtocolPolicy:
              cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
            cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED,
            responseHeadersPolicy,
            trustedKeyGroups: [this.keyGroup],
            functionAssociations: [
              {
                function: appsUrlRewriteFn,
                eventType: cloudfront.FunctionEventType.VIEWER_REQUEST,
              },
            ],
          },
        },
        // Signed Cookie 未保持・期限切れ時の 403 は公開のログイン入口ページを返す。
        // ステータスは 403 のまま維持し、ブラウザではログイン画面を描画しつつ fetch/SW の誤認を防ぐ。
        errorResponses: [
          {
            httpStatus: 403,
            responseHttpStatus: 403,
            responsePagePath: "/auth/login/index.html",
            ttl: Duration.seconds(0),
          },
        ],
      });
      return;
    }

    // Signed Cookies 無効時（従来互換）の単一 Behavior 構成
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

    this.distribution = new cloudfront.Distribution(this, "WebDistribution", {
      comment: "agent-hub 独立 PWA 配信用 CloudFront",
      defaultRootObject: "apps/hub/index.html",
      defaultBehavior: {
        origin: s3Origin,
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

  /**
   * 同一オリジン上で Signed Cookies を Set-Cookie できるよう、
   * /web/auth/session のみ API Gateway HTTP API を CloudFront オリジンとして紐づける。
   */
  public addAuthSessionOrigin(apiEndpoint: string): void {
    const apiDomain = Fn.select(2, Fn.split("/", apiEndpoint));
    const apiOrigin = new origins.HttpOrigin(apiDomain, {
      protocolPolicy: cloudfront.OriginProtocolPolicy.HTTPS_ONLY,
    });

    this.distribution.addBehavior("/web/auth/session", apiOrigin, {
      viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
      allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
      cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
      originRequestPolicy:
        cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
    });
  }
}
