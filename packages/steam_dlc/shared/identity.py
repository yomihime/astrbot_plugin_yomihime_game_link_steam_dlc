"""Decode a successful Steam binding reply without acquiring an identity."""

from collections.abc import Mapping

from .. import _api_v2 as ygl
from .contracts import SteamIdentity
from .steam_ids import account_id32, parse_steam_id


def parse_steam_identity(result, parse_id=parse_steam_id) -> SteamIdentity:
    document = result.document
    if (
        result.status is not ygl.ResultStatus.SUCCESS
        or result.model_facts is not None
        or result.privacy is not ygl.Privacy.PRIVATE
        or document is None
        or document.privacy is not ygl.Privacy.PRIVATE
    ):
        raise ValueError("expected private Steam identity")
    blocks = [b for b in document.ordered_blocks if isinstance(b, ygl.FieldsBlock)]
    if len(blocks) != 1 or set(blocks[0].fields) != {"identity"}:
        raise ValueError("missing identity block")
    row = blocks[0].fields["identity"]
    if not isinstance(row, Mapping) or set(row) != {
        "steam_id64",
        "account_id32",
        "binding_revision",
        "association",
    }:
        raise ValueError("invalid identity fields")
    steam = parse_id(row["steam_id64"])
    account = row["account_id32"]
    revision = row["binding_revision"]
    association = row["association"]
    if (
        type(account) is not int
        or account != account_id32(steam)
        or type(revision) is not int
        or revision < 0
        or not isinstance(association, str)
        or len(association) > 32
    ):
        raise ValueError("inconsistent Steam identity")
    return SteamIdentity(steam, account, revision, association)
