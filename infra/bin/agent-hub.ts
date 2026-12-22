#!/usr/bin/env node
import * as fs from "fs";
import * as path from "path";
import * as cdk from "aws-cdk-lib";
import { AgentHubStack } from "../lib/agent-hub-stack";

const app = new cdk.App();

const rawCognitoDomainPrefix =
  (app.node.tryGetContext("cognitoDomainPrefix") as string | undefined) ??
  process.env.COGNITO_DOMAIN_PREFIX;
const cognitoDomainPrefix = rawCognitoDomainPrefix?.trim() || undefined;

const publicKeyPemContext = app.node.tryGetContext("cloudfrontPublicKeyPem") as
  | string
  | undefined;
const publicKeyPath =
  (app.node.tryGetContext("cloudfrontPublicKeyPath") as string | undefined) ??
  process.env.CLOUDFRONT_PUBLIC_KEY_PATH;

let cloudfrontPublicKeyPem = publicKeyPemContext?.trim();
if (!cloudfrontPublicKeyPem && publicKeyPath) {
  const resolvedPath = path.resolve(publicKeyPath);
  if (!fs.existsSync(resolvedPath)) {
    throw new Error(
      `指定された CloudFront 公開鍵ファイルが見つかりません: ${resolvedPath}`
    );
  }
  cloudfrontPublicKeyPem = fs.readFileSync(resolvedPath, "utf-8").trim();
}

// 付け忘れによる /apps/* 認証解除事故を防ぐため、公開鍵の指定を必須化する
if (!cloudfrontPublicKeyPem) {
  throw new Error(
    [
      "CloudFront 公開鍵が指定されていません（/apps/* の認証保護が外れるのを防ぐため必須です）。",
      "-c cloudfrontPublicKeyPath=<path/to/public-key.pem> または環境変数 CLOUDFRONT_PUBLIC_KEY_PATH を指定してください。",
      "未作成の場合は先に `python3 infra/scripts/setup_cloudfront_signing_key.py` を実行してください。",
    ].join("\n")
  );
}

const cloudfrontSigningKeyParamName = app.node.tryGetContext(
  "cloudfrontSigningKeyParamName"
) as string | undefined;

const vapidParamName = app.node.tryGetContext("vapidParamName") as
  | string
  | undefined;

const vapidPublicKeyParamName = app.node.tryGetContext(
  "vapidPublicKeyParamName"
) as string | undefined;

const rawCookieTtl = app.node.tryGetContext("cloudfrontCookieTtlSeconds");
let cloudfrontCookieTtlSeconds: number | undefined;
if (rawCookieTtl !== undefined) {
  const parsed = Number(rawCookieTtl);
  if (!Number.isFinite(parsed) || !Number.isInteger(parsed) || parsed < 60) {
    throw new Error(
      `cloudfrontCookieTtlSeconds は 60 以上の整数で指定してください: ${String(rawCookieTtl)}`
    );
  }
  cloudfrontCookieTtlSeconds = parsed;
}

new AgentHubStack(app, "AgentHubStack", {
  env: {
    account: process.env.CDK_DEFAULT_ACCOUNT,
    region: process.env.CDK_DEFAULT_REGION ?? "ap-northeast-1",
  },
  cognitoDomainPrefix,
  vapidParamName,
  vapidPublicKeyParamName,
  cloudfrontPublicKeyPem,
  cloudfrontSigningKeyParamName,
  cloudfrontCookieTtlSeconds,
});
