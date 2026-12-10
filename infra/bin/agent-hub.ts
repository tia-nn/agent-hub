#!/usr/bin/env node
import * as cdk from "aws-cdk-lib";
import { AgentHubStack } from "../lib/agent-hub-stack";

const app = new cdk.App();

const cognitoDomainPrefix = app.node.tryGetContext("cognitoDomainPrefix") as
  | string
  | undefined;

new AgentHubStack(app, "AgentHubStack", {
  env: {
    account: process.env.CDK_DEFAULT_ACCOUNT,
    region: process.env.CDK_DEFAULT_REGION ?? "ap-northeast-1",
  },
  cognitoDomainPrefix,
});
