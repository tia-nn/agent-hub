"""認証コンテキスト抽出とロール・アプリ権限チェック。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from common.validation import VALID_ROLES


@dataclass(frozen=True)
class AuthContext:
    """リクエスト実行主体の権限コンテキスト。"""

    channel: str
    principal: str
    allowed_roles: frozenset[str]
    allowed_apps: frozenset[str]
    deployable_apps: frozenset[str] = frozenset()

    def can_read_roles(self, item_roles: list[str]) -> bool:
        """対象アイテムのロールと許可ロールに 1 つ以上重なりがあるか判定する。"""
        return bool(set(item_roles) & self.allowed_roles)

    def can_write_roles(self, target_roles: list[str]) -> bool:
        """対象アイテムの全ロールが自身の許可ロール内に収まっているか判定する。"""
        return bool(target_roles) and set(target_roles).issubset(self.allowed_roles)

    def can_access_app(self, slug: str) -> bool:
        """対象アプリの汎用データ API へアクセス可能か判定する。"""
        return "*" in self.allowed_apps or slug in self.allowed_apps

    def can_deploy_app(self, slug: str) -> bool:
        """対象アプリの PWA バンドルをデプロイ・管理可能か判定する。"""
        return "*" in self.deployable_apps or slug in self.deployable_apps


def _parse_str_list(raw: Any) -> list[str] | None:
    """JSON 配列文字列またはリストを文字列リストとして解釈する。"""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None
    if not isinstance(raw, list):
        return None
    if not all(isinstance(x, str) and x for x in raw):
        return None
    return raw


def extract_auth_context(event: dict[str, Any], channel: str) -> AuthContext | None:
    """API Gateway HTTP API v2.0 イベントから認証コンテキストを取り出す。"""
    request_context = event.get("requestContext")
    if not isinstance(request_context, dict):
        return None
    authorizer = request_context.get("authorizer")
    if not isinstance(authorizer, dict):
        return None

    if channel == "web":
        jwt_data = authorizer.get("jwt")
        if not isinstance(jwt_data, dict):
            return None
        claims = jwt_data.get("claims")
        if not isinstance(claims, dict):
            return None
        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            return None
        # 個人専用 Cognito ユーザーは全ロール・全アプリにアクセス・デプロイできる
        return AuthContext(
            channel="web",
            principal=sub.strip(),
            allowed_roles=frozenset(VALID_ROLES),
            allowed_apps=frozenset({"*"}),
            deployable_apps=frozenset({"*"}),
        )

    if channel == "agent":
        lambda_ctx = authorizer.get("lambda")
        if not isinstance(lambda_ctx, dict):
            return None
        agent_name = lambda_ctx.get("agent_name")
        if not isinstance(agent_name, str) or not agent_name.strip():
            return None
        roles = _parse_str_list(lambda_ctx.get("allowed_roles"))
        apps = _parse_str_list(lambda_ctx.get("allowed_apps"))
        raw_deployable = lambda_ctx.get("deployable_apps")
        deployable = [] if raw_deployable is None else _parse_str_list(raw_deployable)
        if roles is None or apps is None or deployable is None:
            return None
        # 不明なロール名を混入させないよう有効ロールのみ抽出する
        valid_roles = frozenset(r for r in roles if r in VALID_ROLES)
        if not valid_roles:
            return None
        return AuthContext(
            channel="agent",
            principal=agent_name.strip(),
            allowed_roles=valid_roles,
            allowed_apps=frozenset(apps),
            deployable_apps=frozenset(deployable),
        )

    return None
