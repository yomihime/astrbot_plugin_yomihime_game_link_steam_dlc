"""Read and normalize public OpenDota queries using scoped HTTP and cache services."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime

from .._api_v2.errors import CacheUnavailable
from .._api_v2.results import ErrorCode
from .._api_v2.services import HttpRequest
from .._api_v2.storage import CacheLookupStatus, CacheQuery, CacheVisibility
from ..shared.contracts import MatchSummary, PlayerProfile, RecentMatch
from .cache import VERSION, decode_window, valid_projection
from .normalize import normalize_match, normalize_profile, normalize_recent
from .statistics import project_normalized_stats

SOURCE = "opendota"
CACHE_TTL = 300
_MAX_RESPONSE_BYTES = 1_000_000


class QueryFailure(Exception):
    def __init__(self, code: ErrorCode, message: str):
        self.code = code
        self.message = message


async def _fetch(scope, operation, target, limit, match_id):
    query: tuple[tuple[str, str], ...]
    if operation in ("recent", "stats", "last"):
        path = f"/api/players/{target}/matches"
        query = (("significant", "0"), ("limit", str(limit)))
    elif operation == "profile":
        path = f"/api/players/{target}"
        query = ()
    else:
        path = f"/api/matches/{match_id}"
        query = ()
    response = await scope.http.fetch(HttpRequest(SOURCE, path, "GET", query))
    status = response.status_code
    if status == 404:
        raise QueryFailure(ErrorCode.NOT_FOUND, "OpenDota 没有找到该比赛或账号。")
    if status == 429:
        retry = next(
            (v for k, v in response.headers.items() if k.lower() == "retry-after"), None
        )
        suffix = (
            f"（Retry-After: {_safe_retry_after(retry)}）"
            if _safe_retry_after(retry)
            else ""
        )
        raise QueryFailure(
            ErrorCode.RATE_LIMITED, f"OpenDota 请求过于频繁，请稍后重试{suffix}。"
        )
    if status < 200 or status >= 300:
        raise QueryFailure(ErrorCode.UPSTREAM_ERROR, "OpenDota 暂时无法完成查询。")
    body = response.body
    if not isinstance(body, bytes) or len(body) > _MAX_RESPONSE_BYTES:
        raise QueryFailure(ErrorCode.UPSTREAM_ERROR, "OpenDota 响应超出安全读取上限。")
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise QueryFailure(
            ErrorCode.UNPARSED, "OpenDota 返回的数据格式无法识别。"
        ) from None


def _safe_retry_after(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return (
        value[:64]
        if value and len(value) <= 128 and all(ord(ch) >= 32 for ch in value)
        else None
    )


def _cache_key(operation, target, limit, match_id):
    if operation == "match":
        return f"opendota:match:v2:{match_id}"
    if operation in ("stats", "last"):
        return f"opendota:{operation}:v1:{target}:{limit}"
    return f"opendota:{operation}:{target if target is not None else match_id}:{limit if limit is not None else '-'}"


async def load_projection(scope, operation, target, limit, match_id):
    key = _cache_key(operation, target, limit, match_id)
    projection = await _cache_get(scope, key)
    if not valid_projection(operation, projection, target, limit, match_id):
        projection = None
    hit = projection is not None
    if projection is None:
        if operation in ("stats", "last"):
            rows, fetched_at, hit = await _load_window(scope, target, limit)
            projection = _project_list(operation, rows, target, limit)
            projection["fetched_at"] = fetched_at
        else:
            payload = await _fetch(scope, operation, target, limit, match_id)
            projection = _project(operation, payload, target, limit, match_id)
        if operation in ("stats", "last", "match"):
            projection.setdefault("fetched_at", datetime.now(UTC).isoformat())
        await _cache_put(scope, key, projection)
    if operation in ("stats", "last", "match"):
        return {**projection, "cache_hit": hit}
    return projection


async def _load_window(scope, target, limit):
    key = f"opendota:window:v1:{target}:{limit}"
    cached = await _cache_get(scope, key)
    rows = decode_window(cached, target, limit)
    if rows is not None:
        return rows, cached["fetched_at"], True
    payload = await _fetch(scope, "recent", target, limit, None)
    if not isinstance(payload, list):
        raise ValueError("recent matches payload must be a list")
    rows = []
    for entry in payload[:limit]:
        normalized = normalize_recent([entry], limit=1)
        rows.append(normalized[0] if normalized else None)
    fetched_at = datetime.now(UTC).isoformat()
    await _cache_put(
        scope,
        key,
        {
            "account_id32": str(target),
            "limit": limit,
            "fetched_at": fetched_at,
            "rows": [_recent_dict(row) if row is not None else None for row in rows],
        },
    )
    return rows, fetched_at, False


def match_focus(match, target):
    account = str(target)
    found = [p for p in match["players"] if p["account_id32"] == account]
    status = "found" if len(found) == 1 else "ambiguous" if found else "not_found"
    return {
        "account_id32": account,
        "status": status,
        "player": found[0] if status == "found" else None,
        "anonymous_players": sum(p["account_id32"] is None for p in match["players"]),
    }


async def _cache_get(scope, key):
    try:
        result = await scope.cache.lookup(CacheQuery(key, CacheVisibility.PUBLIC))
    except CacheUnavailable:
        return None
    if result.status is not CacheLookupStatus.HIT or result.entry is None:
        return None
    if (
        type(result.entry.payload.get("schema_version")) is not int
        or result.entry.payload.get("schema_version") != VERSION
    ):
        return None
    projection = result.entry.payload.get("projection")
    return projection if isinstance(projection, Mapping) else None


async def _cache_put(scope, key, projection):
    try:
        await scope.cache.put(
            key,
            {"schema_version": VERSION, "projection": projection},
            ttl_seconds=CACHE_TTL,
            visibility=CacheVisibility.PUBLIC,
        )
    except CacheUnavailable:
        return


def _project_list(operation, rows, target, limit):
    stats = project_normalized_stats(rows, limit=limit)
    if operation == "stats":
        return {"account_id32": str(target), "stats": stats}
    valid = [row for row in rows if row is not None]
    if not valid:
        raise QueryFailure(
            ErrorCode.NO_RECORDS,
            "OpenDota 返回的最近20场范围内没有有效比赛；未继续查找更早比赛。",
        )
    return {
        "account_id32": str(target),
        "match_id": valid[0].match_id,
        "requested_limit": limit,
        **{
            name: stats[name]
            for name in (
                "received_count",
                "sample_count",
                "invalid_count",
                "duplicate_count",
                "coverage",
            )
        },
    }


def _project(operation, payload, target, limit, match_id):
    if operation == "recent":
        rows = normalize_recent(payload, limit=limit)
        if not rows:
            raise QueryFailure(
                ErrorCode.NO_RECORDS, "OpenDota 当前没有可展示的公开战绩。"
            )
        return {
            "account_id32": str(target),
            "matches": [_recent_dict(row) for row in rows],
        }
    if operation == "profile":
        profile = normalize_profile(payload, target)
        if all(
            profile_value is None
            for profile_value in (
                profile.name,
                profile.steam_id64,
                profile.rank_tier,
                profile.leaderboard_rank,
                profile.profile_url,
            )
        ):
            raise QueryFailure(
                ErrorCode.NO_RECORDS, "OpenDota 当前没有可展示的公开玩家资料。"
            )
        return {"account_id32": str(target), "profile": _profile_dict(profile)}
    match = normalize_match(payload, match_id)
    players = [_player_dict(player) for player in match.players]
    if (
        match.start_time is None
        and match.duration is None
        and match.game_mode is None
        and not players
    ):
        raise QueryFailure(
            ErrorCode.NO_RECORDS, "OpenDota 当前没有可展示的公开比赛资料。"
        )
    return {"match": _match_dict(match)}


def _recent_dict(row: RecentMatch):
    return {
        name: getattr(row, name)
        for name in (
            "match_id",
            "start_time",
            "hero_id",
            "game_mode",
            "outcome",
            "kills",
            "deaths",
            "assists",
            "duration",
        )
    }


def _profile_dict(profile: PlayerProfile):
    result = {
        name: getattr(profile, name)
        for name in (
            "account_id32",
            "name",
            "steam_id64",
            "rank_tier",
            "leaderboard_rank",
            "profile_url",
        )
    }
    result["account_id32"] = str(profile.account_id32)
    return result


def _player_dict(player):
    result = {
        name: getattr(player, name)
        for name in (
            "account_id32",
            "player_slot",
            "hero_id",
            "kills",
            "deaths",
            "assists",
            "outcome",
            "name",
            "level",
            "gold_per_min",
            "xp_per_min",
            "last_hits",
            "denies",
            "hero_damage",
            "tower_damage",
            "hero_healing",
            "items",
            "backpack",
            "neutral_item",
        )
    }
    if result["account_id32"] is not None:
        result["account_id32"] = str(result["account_id32"])
    return result


def _match_dict(match: MatchSummary):
    return {
        "match_id": match.match_id,
        "start_time": match.start_time,
        "duration": match.duration,
        "game_mode": match.game_mode,
        "radiant_win": match.radiant_win,
        "players": [_player_dict(player) for player in match.players[:10]],
    }
