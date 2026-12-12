"""SDK-backed Dota 2 public query capabilities."""

from __future__ import annotations

import json
import logging
import re
import shlex
from collections.abc import Mapping
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .. import _api_v2 as ygl
from .._api_v2.contexts import InvocationOrigin, InvocationView
from .._api_v2.declarations import CapabilityReference
from .._api_v2.errors import (
    AccessDenied,
    CacheUnavailable,
    InvalidInvocation,
    OperationTimeout,
    ServiceUnavailable,
    SourceHttpError,
)
from .._api_v2.results import ErrorCode, ResultStatus
from .._api_v2.services import (
    CapabilityHealth,
    HealthReport,
    HealthStatus,
    HttpRequest,
    ModuleHandlers,
    ModuleServices,
)
from .._api_v2.storage import (
    CacheLookupStatus,
    CacheQuery,
    CacheVisibility,
)
from ..shared.hero_names import HERO_NAMES
from ..shared.identity import parse_steam_identity
from ..shared.output import failure, success
from ..shared.steam_ids import parse_dota_account
from .analysis import MAX_RESPONSE_BYTES as ANALYSIS_MAX_BYTES
from .analysis import (
    FocusError,
    analysis_result,
    normalize_analysis,
    plain,
    select_focus,
    valid_cached_analysis,
)
from .display import report_result
from .queries import CACHE_TTL, SOURCE, QueryFailure, load_projection, match_focus
from .subs import (
    COLLECTOR_ID,
    COMPOSER_ID,
    TYPE_ID,
    DotaMatchCollector,
    DotaMatchComposer,
    DotaMatchEvaluator,
    DotaMatchProjector,
)

_MATCH_ID = re.compile(r"[1-9][0-9]{0,23}\Z")
_DECIMAL = re.compile(r"[0-9]+\Z")
_LOG = logging.getLogger(__name__)


class Factory:
    async def create(self, services: ModuleServices) -> "Dota2Module":
        return Dota2Module(services)


class Dota2Module:
    def __init__(self, services: ModuleServices) -> None:
        self._services = services
        self._started = False

    def handlers(self) -> ModuleHandlers:
        return ModuleHandlers(
            capabilities={
                "recent": _Query(self, "recent"),
                "recent_explicit": _Query(self, "recent"),
                "profile": _Query(self, "profile"),
                "profile_explicit": _Query(self, "profile"),
                "match": _Query(self, "match"),
                "match_explicit": _Query(self, "match"),
                "stats": _Query(self, "stats"),
                "stats_explicit": _Query(self, "stats"),
                "last": _Query(self, "last"),
                "last_explicit": _Query(self, "last"),
                "analyze": _Query(self, "analyze"),
                "analyze_explicit": _Query(self, "analyze"),
                "status": _Status(self),
                "watch": _Manage(self, "watch"),
                "watchlist": _Manage(self, "list"),
                "unwatch": _Manage(self, "unwatch"),
            },
            collectors={COLLECTOR_ID: DotaMatchCollector(self._services)},
            evaluators={TYPE_ID: DotaMatchEvaluator()},
            event_composers={COMPOSER_ID: DotaMatchComposer()},
            event_projectors={COMPOSER_ID: DotaMatchProjector()},
        )

    async def start(self) -> None:
        self._started = True

    async def stop(self) -> None:
        self._started = False

    async def check_health(self) -> HealthReport:
        state = HealthStatus.AVAILABLE if self._started else HealthStatus.UNAVAILABLE
        reason = None if self._started else "Dota2 module is stopped"
        return HealthReport(
            capabilities={
                capability: CapabilityHealth(status=state, reason=reason)
                for capability in (
                    "recent",
                    "recent_explicit",
                    "profile",
                    "profile_explicit",
                    "match",
                    "match_explicit",
                    "stats",
                    "stats_explicit",
                    "last",
                    "last_explicit",
                    "analyze",
                    "analyze_explicit",
                    "status",
                    "watch",
                    "watchlist",
                    "unwatch",
                )
            }
        )


class _Status:
    def __init__(self, owner):
        self.owner = owner

    async def invoke(self, context: InvocationView, parameters: ygl.JsonObject):
        del parameters
        budget = None
        budget_text = "OpenDota 每小时请求预算：未知；RPH 未知；已用 未知；剩余 未知；恢复时间 未知。"
        enabled, interval = True, 300
        try:
            config = await self.owner._services.config.current()
            enabled = config.values.get("subscription_enabled", True) is True
            interval = config.values.get("poll_interval_seconds", 300)
            scope = await self.owner._services.scopes.bind(context)
            try:
                current = await scope.http.budget(SOURCE)
            except ServiceUnavailable:
                current = None
            if current is not None:
                limit, used, remaining = (
                    current.requests_per_hour,
                    current.used,
                    current.remaining,
                )
                recovery = current.next_available_at
                if (
                    current.source_id != SOURCE
                    or (limit is not None and (type(limit) is not int or limit <= 0))
                    or type(used) is not int
                    or used < 0
                    or (
                        remaining is not None
                        and (type(remaining) is not int or remaining < 0)
                    )
                    or (
                        recovery is not None
                        and (
                            not isinstance(recovery, datetime)
                            or recovery.tzinfo is None
                            or recovery.utcoffset() is None
                        )
                    )
                ):
                    raise ValueError("unreadable OpenDota budget")
                next_available = (
                    recovery.astimezone(UTC).isoformat() if recovery else None
                )
                budget = {
                    "requests_per_hour": limit,
                    "used": used,
                    "remaining": remaining,
                    "next_available_at": next_available,
                }
                state = (
                    "预算耗尽"
                    if remaining == 0
                    else "来源冷却"
                    if recovery is not None
                    else "正常"
                    if remaining is not None
                    else "未知"
                )
                recovery_text = next_available or (
                    "无需等待" if remaining is not None and remaining > 0 else "未知"
                )
                budget_text = (
                    f"OpenDota 每小时请求预算（{state}）："
                    f"RPH {limit if limit is not None else '未知'}；已用 {used}；"
                    f"剩余 {remaining if remaining is not None else '未知'}；"
                    f"恢复时间 {recovery_text}。"
                )
        except (InvalidInvocation, AccessDenied, OperationTimeout, ServiceUnavailable):
            raise
        except Exception:
            # Missing budget evidence is unknown, never a fabricated full quota.
            pass
        return success(
            "Dota 2 状态",
            [
                "最近战绩、近期样本统计、玩家资料、上一场和指定玩家战报已实现；使用 OpenDota 公开数据，不提交解析。",
                f"自动订阅：{'开启' if enabled else '暂停'}；轮询间隔 {interval} 秒。",
                budget_text,
                "在目标会话使用 /ygl dota2 watch [账号]、watchlist、unwatch <账号或订阅编号> 管理自己的关注。",
            ],
            {
                "module": "dota2",
                "implemented": True,
                "source": SOURCE,
                "subscription": {
                    "enabled": enabled,
                    "poll_interval_seconds": interval,
                    "management": "current_session_commands",
                },
                "opendota_budget": budget,
            },
        )


class _Query:
    def __init__(self, owner: Dota2Module, operation: str) -> None:
        self.owner = owner
        self.operation = operation

    async def invoke(self, context: InvocationView, parameters: ygl.JsonObject):
        if not self.owner._started:
            return failure(ErrorCode.MODULE_UNAVAILABLE, "Dota 2 模块当前未运行。")
        selected_last = False
        try:
            if self.operation == "analyze":
                return await _invoke_analysis(self.owner._services, context, parameters)
            target, limit, match_id, default_target = await _resolve_input(
                self.owner._services, context, parameters, self.operation
            )
            scope = await self.owner._services.scopes.bind(context)
            if self.operation == "last":
                selection = await load_projection(scope, "last", target, 20, None)
                selected_last = True
                projection = await load_projection(
                    scope, "match", None, None, selection["match_id"]
                )
                projection = {**projection, "last": selection}
            else:
                projection = await load_projection(
                    scope, self.operation, target, limit, match_id
                )
            if self.operation in ("last", "match") and target is not None:
                projection = {
                    **projection,
                    "focus": match_focus(projection["match"], target),
                }
            timezone_name = await _timezone_name(self.owner._services)
            return _result(self.operation, projection, default_target, timezone_name)
        except QueryFailure as exc:
            message = exc.message
            if selected_last:
                message += " 最近列表首条有效比赛的详情未能取得；未改查更早比赛。"
            return failure(exc.code, message)
        except SourceHttpError as exc:
            return _source_failure(exc)
        except OperationTimeout:
            return failure(ErrorCode.UPSTREAM_ERROR, "OpenDota 查询超时，请稍后重试。")
        except (InvalidInvocation, AccessDenied):
            return failure(
                ErrorCode.MODULE_UNAVAILABLE, "本次调用授权已失效，请重新发起查询。"
            )
        except ServiceUnavailable:
            return failure(ErrorCode.MODULE_UNAVAILABLE, "Dota 2 查询服务暂不可用。")
        except (ValueError, TypeError, json.JSONDecodeError):
            return failure(ErrorCode.UNPARSED, "OpenDota 返回的数据格式无法识别。")
        except Exception as exc:
            _LOG.warning(
                "Dota query failed operation=%s type=%s",
                self.operation,
                type(exc).__name__,
            )
            return failure(ErrorCode.MODULE_UNAVAILABLE, "Dota 2 查询服务暂不可用。")


class _Manage:
    def __init__(self, owner, action):
        self.owner = owner
        self.action = action

    async def invoke(self, context, parameters):
        # Core validates exact issuer provenance again for every CRUD operation.
        if (
            context.origin is not InvocationOrigin.COMMAND
            or context.parent_id is not None
        ):
            return failure(
                ErrorCode.AUTH_REQUIRED,
                "请在当前群或私聊使用 /ygl dota2 命令管理自己的订阅。",
            )
        if not self.owner._started:
            return failure(ErrorCode.MODULE_UNAVAILABLE, "Dota 2 模块当前未运行。")
        services = self.owner._services
        try:
            raw = parameters.get("command", "")
            if not isinstance(raw, str):
                raise ValueError
            args = _command_tokens(raw)
            if self.action == "watch":
                if len(args) > 1:
                    raise ValueError
                config = await services.config.current()
                if config.values.get("subscription_enabled", True) is False:
                    return failure(
                        ErrorCode.MODULE_UNAVAILABLE,
                        "Dota 2 自动订阅当前暂停；已有订阅可以查看和取消。",
                    )
                account = (
                    _explicit_account(args[0])
                    if args
                    else await _default_account(services, context)
                )
                request = ygl.SubscriptionRequest(
                    TYPE_ID,
                    {"account_id32": account},
                    {"account_id32": account},
                    "instant",
                    creation_key=f"match-watch:{account}",
                )
                view = await services.subscriptions.create_request(context, request)
                return success(
                    "Dota 2 订阅",
                    [
                        f"已关注玩家 {account}；重复创建会复用当前订阅。",
                        f"订阅编号：{view.subscription_id}；版本：{view.revision}。",
                        "首次完整读取只记录已有比赛，之后收录的新比赛会发到当前会话。",
                        "取消：/ygl dota2 unwatch <玩家ID或订阅编号>",
                    ],
                    privacy=ygl.Privacy.PUBLIC,
                )
            views = await services.subscriptions.list_current(context)
            own = [view for view in views if "account_id32" in view.filters]
            if self.action == "list":
                if args:
                    raise ValueError
                return success(
                    "我的 Dota 2 订阅",
                    [
                        f"玩家 {view.filters['account_id32']} · {view.subscription_id} · 版本 {view.revision} · {_subscription_state(view)}"
                        for view in own
                    ]
                    or ["当前会话没有你的 Dota 2 订阅。"],
                    privacy=ygl.Privacy.PUBLIC,
                )
            if len(args) != 1:
                raise ValueError
            target = args[0]
            try:
                account = parse_dota_account(target)
            except ValueError:
                account = None
            matches = [
                view
                for view in own
                if view.subscription_id == target
                or view.filters["account_id32"] == account
            ]
            if not matches:
                return failure(
                    ErrorCode.NOT_FOUND,
                    "当前会话没有找到你的该订阅。",
                    privacy=ygl.Privacy.PUBLIC,
                )
            for view in matches:
                await services.subscriptions.cancel(
                    context, view.subscription_id, expected_revision=view.revision
                )
            return success(
                "Dota 2 订阅",
                ["已取消关注。重新订阅后会重新记录已有比赛。"],
                privacy=ygl.Privacy.PUBLIC,
            )
        except QueryFailure as exc:
            return failure(exc.code, exc.message)
        except (ValueError, TypeError):
            return failure(
                ErrorCode.PARAMETER_ERROR,
                "用法：/ygl dota2 watch [ID32或SteamID64]；watchlist；unwatch <玩家ID或订阅编号>。",
            )
        except Exception:
            return failure(
                ErrorCode.MODULE_UNAVAILABLE,
                "订阅操作未完成；请在当前会话重试并查看最新状态。",
                privacy=ygl.Privacy.PUBLIC,
            )


def _subscription_state(view):
    state = getattr(view, "evaluation_state", None)
    values = (
        state.value if state is not None and isinstance(state.value, Mapping) else {}
    )
    if not values.get("initialized"):
        return "正在等待首次完整读取比赛记录"
    return f"已记录已有比赛。待处理 {len(values.get('pending', ()))} 场，因恢复窗口或积压上限跳过 {values.get('omitted_count', 0)} 场"


def _source_failure(exc: SourceHttpError):
    if exc.status_code == 404:
        return failure(ErrorCode.NOT_FOUND, "OpenDota 没有找到该比赛或账号。")
    if exc.status_code == 429:
        retry_after = _retry_after_seconds(getattr(exc, "retry_after_seconds", None))
        return failure(
            ErrorCode.RATE_LIMITED,
            "OpenDota 请求过于频繁，请稍后重试。",
            retry_after_seconds=retry_after,
        )
    if exc.status_code is not None:
        return failure(ErrorCode.UPSTREAM_ERROR, "OpenDota 暂时无法完成查询。")
    if exc.code == "timeout":
        return failure(ErrorCode.UPSTREAM_ERROR, "OpenDota 查询超时，请稍后重试。")
    if exc.code == "rate_limited":
        return failure(
            ErrorCode.RATE_LIMITED, "OpenDota 请求额度暂不可用，请稍后重试。"
        )
    return failure(ErrorCode.MODULE_UNAVAILABLE, "OpenDota 数据源暂时不可用。")


async def _invoke_analysis(services, context, parameters):
    command = (
        context.origin is InvocationOrigin.COMMAND
        and not context.capability_id.endswith("_explicit")
    )
    refresh = parameters.get("refresh", False)
    if type(refresh) is not bool:
        raise QueryFailure(ErrorCode.PARAMETER_ERROR, "refresh必须是布尔值。")
    if command:
        args = _command_tokens(parameters.get("command", ""))
        if not args or not _MATCH_ID.fullmatch(args[0]):
            raise QueryFailure(
                ErrorCode.PARAMETER_ERROR,
                "用法：/ygl dota2 analyze <比赛ID> [--account <账号或唯一昵称>] [--refresh]",
            )
        match_id, target, index = args[0], None, 1
        while index < len(args):
            if args[index] == "--account" and target is None and index + 1 < len(args):
                target, index = args[index + 1], index + 2
            elif args[index] == "--refresh" and not refresh:
                refresh, index = True, index + 1
            else:
                raise QueryFailure(ErrorCode.PARAMETER_ERROR, "分析命令参数无效。")
        if target is None or target in ("我", "self", "me"):
            target = str(await _default_account(services, context))
    else:
        match_id, target = parameters.get("match_id"), parameters.get("account")
        if (
            not isinstance(match_id, str)
            or not _MATCH_ID.fullmatch(match_id)
            or not isinstance(target, str)
            or not 1 <= len(target) <= 80
            or target in ("我", "self", "me")
        ):
            raise QueryFailure(
                ErrorCode.PARAMETER_ERROR,
                "详细分析工具需要明确比赛ID和参赛账号或本局唯一昵称。",
            )
    scope = await services.scopes.bind(context)
    key = f"opendota:match_analysis:v1:{match_id}"
    projection = None
    if not refresh:
        try:
            saved = await scope.cache.lookup(CacheQuery(key, CacheVisibility.PUBLIC))
            if saved.status is CacheLookupStatus.HIT and saved.entry is not None:
                candidate = plain(saved.entry.payload)
                if (
                    valid_cached_analysis(candidate, match_id)
                    and len(json.dumps(candidate, allow_nan=False).encode()) <= 512_000
                ):
                    projection = candidate
        except (CacheUnavailable, TypeError, ValueError):
            pass
    if projection is None:
        response = await scope.http.fetch(
            HttpRequest(SOURCE, f"/api/matches/{match_id}")
        )
        if response.status_code == 404:
            raise QueryFailure(ErrorCode.NOT_FOUND, "OpenDota尚未收录这场比赛。")
        if response.status_code == 429:
            raise QueryFailure(
                ErrorCode.RATE_LIMITED, "OpenDota请求额度暂不可用，请稍后重试。"
            )
        if not 200 <= response.status_code < 300:
            raise QueryFailure(ErrorCode.UPSTREAM_ERROR, "OpenDota暂时无法提供该比赛。")
        if type(response.body) is not bytes or len(response.body) > ANALYSIS_MAX_BYTES:
            raise QueryFailure(
                ErrorCode.UPSTREAM_ERROR,
                "详细比赛响应超过4MB读取上限，请稍后重试。",
            )
        projection = normalize_analysis(
            json.loads(response.body.decode("utf-8")), match_id
        )
        projection["fetched_at"] = datetime.now(UTC).isoformat()
        projection["cached_at"] = projection["fetched_at"]
        try:
            await scope.cache.put(
                key,
                projection,
                ttl_seconds=CACHE_TTL,
                visibility=CacheVisibility.PUBLIC,
            )
        except CacheUnavailable:
            pass
    try:
        focus = select_focus(projection, target)
    except FocusError as exc:
        if exc.status == "ambiguous":
            return ygl.CapabilityResult(
                "steam-dlc-dota2-focus",
                ResultStatus.NEEDS_SELECTION,
                document=ygl.DisplayDocument(
                    "请选择明确参赛账号",
                    "本局有同名玩家",
                    (ygl.TextBlock("候选ID32：" + ", ".join(exc.candidates)),),
                ),
            )
        message = (
            "该玩家在本局匿名或缺少可验证阵营，不能猜测视角。"
            if exc.status == "anonymous"
            else "该账号/昵称未在本局可验证参赛玩家中找到。"
        )
        raise QueryFailure(ErrorCode.NOT_FOUND, message) from None
    return analysis_result(projection, focus, command=command)


async def _resolve_input(services, context, parameters, operation):
    command_input = (
        context.origin is InvocationOrigin.COMMAND
        and not context.capability_id.endswith("_explicit")
    )
    if operation == "match":
        if command_input:
            raw = parameters.get("command")
            if not isinstance(raw, str):
                raise QueryFailure(ErrorCode.PARAMETER_ERROR, "请提供比赛 ID。")
            args = _command_tokens(raw)
            if (
                len(args) not in (1, 3)
                or not _MATCH_ID.fullmatch(args[0])
                or (len(args) == 3 and args[1] != "--account")
            ):
                raise QueryFailure(
                    ErrorCode.PARAMETER_ERROR,
                    "用法：/ygl dota2 match <比赛ID> [--account <账号>]",
                )
            target = _explicit_account(args[2]) if len(args) == 3 else None
            return target, None, args[0], False
        match_id = parameters.get("match_id")
        if not isinstance(match_id, (str, int)) or isinstance(match_id, bool):
            raise QueryFailure(
                ErrorCode.PARAMETER_ERROR, "比赛查询需要明确提供比赛 ID。"
            )
        match_id = str(match_id)
        if not _MATCH_ID.fullmatch(match_id):
            raise QueryFailure(ErrorCode.PARAMETER_ERROR, "比赛 ID 必须是正整数。")
        target = (
            _explicit_account(parameters["account"])
            if "account" in parameters
            else None
        )
        return target, None, match_id, False

    if command_input:
        raw = parameters.get("command")
        if not isinstance(raw, str):
            raise QueryFailure(ErrorCode.PARAMETER_ERROR, "命令参数格式无效。")
        args = _command_tokens(raw)
        if operation in ("recent", "stats"):
            account_text, limit = _parse_recent_args(
                args,
                default=20 if operation == "stats" else 5,
                operation=operation,
            )
        else:
            if len(args) > 1:
                raise QueryFailure(
                    ErrorCode.PARAMETER_ERROR, f"用法：/ygl dota2 {operation} [账号]"
                )
            account_text, limit = (
                (args[0] if args else None),
                20 if operation == "last" else 5,
            )
        if account_text is None:
            account = await _default_account(services, context)
            return account, limit or 5, None, True
        try:
            return parse_dota_account(account_text), limit or 5, None, False
        except ValueError:
            raise QueryFailure(
                ErrorCode.PARAMETER_ERROR, "账号必须是合法 Dota ID32 或 SteamID64。"
            ) from None

    account = parameters.get("account")
    if not isinstance(account, str):
        raise QueryFailure(ErrorCode.PARAMETER_ERROR, "工具查询必须明确提供账号。")
    try:
        account_id = parse_dota_account(account)
    except ValueError:
        raise QueryFailure(
            ErrorCode.PARAMETER_ERROR, "账号必须是合法 Dota ID32 或 SteamID64。"
        ) from None
    limit = 20 if operation in ("stats", "last") else 5
    if operation in ("recent", "stats"):
        value = parameters.get("limit", limit)
        if isinstance(value, bool):
            raise QueryFailure(
                ErrorCode.PARAMETER_ERROR, "场次数量必须是 1 到 20 的整数。"
            )
        if isinstance(value, str) and _DECIMAL.fullmatch(value):
            value = int(value)
        if not isinstance(value, int) or not 1 <= value <= 20:
            raise QueryFailure(
                ErrorCode.PARAMETER_ERROR, "场次数量必须是 1 到 20 的整数。"
            )
        limit = value
    return account_id, limit, None, False


def _command_tokens(raw: str) -> list[str]:
    if len(raw) > 256:
        raise QueryFailure(ErrorCode.PARAMETER_ERROR, "命令参数过长。")
    try:
        return shlex.split(raw, posix=True)
    except ValueError:
        raise QueryFailure(ErrorCode.PARAMETER_ERROR, "命令参数格式无效。") from None


def _explicit_account(value):
    if not isinstance(value, str):
        raise QueryFailure(
            ErrorCode.PARAMETER_ERROR, "账号必须是 Dota ID32 或 SteamID64 字符串。"
        )
    try:
        return parse_dota_account(value)
    except ValueError:
        raise QueryFailure(
            ErrorCode.PARAMETER_ERROR, "账号必须是合法 Dota ID32 或 SteamID64。"
        ) from None


def _parse_recent_args(
    args: list[str], *, default=5, operation="recent"
) -> tuple[str | None, int]:
    account = None
    limit = default
    limit_seen = False
    index = 0
    while index < len(args):
        token = args[index]
        if (
            token == "--limit"
            and index + 1 < len(args)
            and _DECIMAL.fullmatch(args[index + 1])
        ):
            if limit_seen:
                raise QueryFailure(ErrorCode.PARAMETER_ERROR, "--limit 只能指定一次。")
            limit = int(args[index + 1])
            limit_seen = True
            index += 2
        elif token.startswith("--"):
            raise QueryFailure(ErrorCode.PARAMETER_ERROR, "支持的参数只有 --limit N。")
        elif account is None:
            account = token
            index += 1
        else:
            raise QueryFailure(
                ErrorCode.PARAMETER_ERROR,
                f"用法：/ygl dota2 {operation} [账号] [--limit N]",
            )
    if not 1 <= limit <= 20:
        raise QueryFailure(ErrorCode.PARAMETER_ERROR, "场次数量必须是 1 到 20。")
    return account, limit


async def _default_account(services, context) -> int:
    try:
        scope = await services.scopes.bind(context)
        result = await scope.dependencies.invoke(
            context,
            CapabilityReference("steam_dlc/steam", "identity"),
            {},
        )
    except (InvalidInvocation, AccessDenied):
        raise
    except (OperationTimeout, ServiceUnavailable):
        raise
    except Exception:
        raise QueryFailure(
            ErrorCode.MODULE_UNAVAILABLE, "Steam 身份服务当前不可用。"
        ) from None
    if result.status is not ResultStatus.SUCCESS:
        code = result.error.code if result.error is not None else None
        if code is ErrorCode.UNBOUND:
            raise QueryFailure(
                ErrorCode.UNBOUND, "你还没有绑定 Steam 账号，请先执行 /ygl steam bind。"
            )
        raise QueryFailure(ErrorCode.MODULE_UNAVAILABLE, "Steam 身份服务当前不可用。")
    try:
        return parse_steam_identity(result).account_id32
    except ValueError:
        raise QueryFailure(
            ErrorCode.MODULE_UNAVAILABLE, "Steam 身份服务返回了无效身份。"
        ) from None


def _result(operation, projection, default_target, timezone_name):
    if operation in ("stats", "last", "match"):
        return report_result(operation, projection, default_target, timezone_name)
    if operation == "recent":
        account = projection["account_id32"]
        label = "本次查询账号" if default_target else "账号"
        lines = [f"Dota 2 最近战绩（{label} {account}）："]
        facts = {"account_id32": account, "matches": projection["matches"][:20]}
        for row in facts["matches"]:
            hero = _hero(row["hero_id"])
            time_text = _format_time(row["start_time"], timezone_name)
            lines.append(
                f"{time_text} | 比赛 {row['match_id']} | {hero} | {_mode(row['game_mode'])} | "
                f"{_outcome_label(row['outcome'])} | {row['kills'] if row['kills'] is not None else '?'}-"
                f"{row['deaths'] if row['deaths'] is not None else '?'}-"
                f"{row['assists'] if row['assists'] is not None else '?'} | {_duration(row['duration'])}"
            )
        return success(
            "Dota 2 最近战绩",
            lines,
            None if default_target else facts,
            warnings=("未知胜负不会计作失败。",),
        )
    if operation == "profile":
        account = projection["account_id32"]
        profile = projection["profile"]
        label = "本次查询账号" if default_target else "账号"
        lines = [f"Dota 2 玩家资料（{label} {account}）"]
        lines.append(f"昵称：{profile['name'] or '未提供'}")
        if not default_target:
            lines.append(f"SteamID64：{profile['steam_id64'] or '未提供'}")
        from .labels import rank_label

        lines.append(
            f"段位：{rank_label(profile['rank_tier'])}（原始值 {profile['rank_tier'] if profile['rank_tier'] is not None else '未提供'}）"
        )
        lines.append(
            f"排行榜名次：{profile['leaderboard_rank'] if profile['leaderboard_rank'] is not None else '未提供'}"
        )
        if profile["profile_url"] and not default_target:
            lines.append(f"主页：{profile['profile_url']}")
        facts = {"account_id32": account, "profile": profile}
        return success("Dota 2 玩家资料", lines, None if default_target else facts)


async def _timezone_name(services):
    try:
        config = await services.config.current()
    except (InvalidInvocation, AccessDenied, OperationTimeout, ServiceUnavailable):
        raise
    except Exception:
        return "Asia/Shanghai"
    values = config.values if isinstance(config.values, Mapping) else {}
    candidate = values.get("timezone", values.get("display_timezone", "Asia/Shanghai"))
    if not isinstance(candidate, str) or len(candidate) > 64:
        return "Asia/Shanghai"
    try:
        ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError):
        return "Asia/Shanghai"
    return candidate


def _format_time(value, timezone_name):
    if value is None:
        return "时间未提供"
    try:
        stamp = datetime.fromtimestamp(value, tz=UTC)
        return stamp.astimezone(ZoneInfo(timezone_name)).strftime(
            "%Y-%m-%d %H:%M:%S %Z"
        )
    except (OverflowError, OSError, ValueError, ZoneInfoNotFoundError):
        return "时间未提供"


def _duration(value):
    if value is None:
        return "时长未提供"
    return f"{value // 60}分{value % 60:02d}秒"


def _hero(value):
    if not isinstance(value, int) or isinstance(value, bool):
        return "英雄未提供"
    return HERO_NAMES.get(value, f"英雄#{value}")


def _outcome_label(value):
    return {"win": "胜利", "loss": "失败", "unknown": "未知"}.get(value, "未知")


def _retry_after_seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 <= value <= 86_400:
        return None
    return value


def _mode(value):
    from .labels import mode_label

    return mode_label(value)
