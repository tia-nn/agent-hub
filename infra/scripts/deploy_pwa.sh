#!/usr/bin/env bash
# 非公開 Artifact PWA を別 Private リポジトリ等から S3 (/apps/<slug>/) へ個別デプロイするスクリプト。
# 使い方:
#   ./infra/scripts/deploy_pwa.sh <app-slug> <source-dir> [--profile agent-hub-prd] [--region ap-northeast-1] [--stack AgentHubStack]

set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "使い方: $0 <app-slug> <source-dir> [--profile PROFILE] [--region REGION] [--stack STACK]" >&2
  exit 1
fi

APP_SLUG="$1"
SOURCE_DIR="$2"
shift 2

PROFILE="agent-hub-prd"
REGION="ap-northeast-1"
STACK_NAME="AgentHubStack"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --profile)
      PROFILE="$2"
      shift 2
      ;;
    --region)
      REGION="$2"
      shift 2
      ;;
    --stack)
      STACK_NAME="$2"
      shift 2
      ;;
    *)
      echo "エラー: 不明なオプションです: $1" >&2
      exit 1
      ;;
  esac
done

if ! [[ "$APP_SLUG" =~ ^[a-z0-9][a-z0-9-]{0,63}$ ]]; then
  echo "エラー: app-slug は小文字英数字とハイフン（1〜64文字）で指定してください: $APP_SLUG" >&2
  exit 1
fi

if [ "$APP_SLUG" = "hub" ]; then
  echo "エラー: システム予約アプリ 'hub' は個別デプロイできません（CDK デプロイを使用してください）。" >&2
  exit 1
fi

if [ ! -d "$SOURCE_DIR" ]; then
  echo "エラー: ソースディレクトリが存在しません: $SOURCE_DIR" >&2
  exit 1
fi

OUTPUTS_JSON=$(aws cloudformation describe-stacks \
  --profile "$PROFILE" \
  --region "$REGION" \
  --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs" \
  --output json)

BUCKET_NAME=$(printf '%s' "$OUTPUTS_JSON" | jq -r '.[] | select(.OutputKey=="WebBucketName") | .OutputValue')
DISTRIBUTION_ID=$(printf '%s' "$OUTPUTS_JSON" | jq -r '.[] | select(.OutputKey=="DistributionId") | .OutputValue')

if [ -z "$BUCKET_NAME" ] || [ "$BUCKET_NAME" = "null" ] || [ -z "$DISTRIBUTION_ID" ] || [ "$DISTRIBUTION_ID" = "null" ]; then
  echo "エラー: スタック '$STACK_NAME' から WebBucketName / DistributionId を取得できませんでした（最新の cdk deploy が必要です）。" >&2
  exit 1
fi

echo "S3 へ同期中: $SOURCE_DIR -> s3://$BUCKET_NAME/apps/$APP_SLUG/"
aws s3 sync "$SOURCE_DIR" "s3://$BUCKET_NAME/apps/$APP_SLUG/" \
  --delete \
  --cache-control "no-cache" \
  --profile "$PROFILE" \
  --region "$REGION"

echo "CloudFront キャッシュ無効化中: /apps/$APP_SLUG/*"
aws cloudfront create-invalidation \
  --distribution-id "$DISTRIBUTION_ID" \
  --paths "/apps/$APP_SLUG/*" \
  --profile "$PROFILE" \
  --output json | jq -r '.Invalidation | "Invalidation ID: \(.Id) (\(.Status))"'

echo "完了: /apps/$APP_SLUG/ のデプロイが終了しました。"
