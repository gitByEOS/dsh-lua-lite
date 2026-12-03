"""显式模型候选：连接配置只在确认后绑定，凭据不进入公开数据。"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import unicodedata

from dsh_lua import ApplicationError
from dsh_lua.api import MAX_CONTEXT
from dsh_lua.host.model_http import EFFORTS, responses_endpoint


@dataclass(frozen=True)
class ModelChoice:
    id: str
    label: str
    provider: str
    base_url: str
    model: str
    effort: str | None
    max_context: int | None
    api_key_env: str | None


def parse_model(value):
    value = _text(value, "invalid_model")
    if "[" not in value and "]" not in value:
        return value, None
    match = re.fullmatch(r"([^\[\]]+)\[([0-9]{1,19})([kKmM]?)\]", value)
    if match is None or not match[1].strip():
        raise ApplicationError("invalid_max_context")
    maximum = int(match[2]) * {"": 1, "k": 1000, "m": 1000000}[match[3].lower()]
    if not 1 <= maximum <= MAX_CONTEXT:
        raise ApplicationError("invalid_max_context")
    return match[1].strip(), maximum


def _text(value, code="invalid_models_file"):
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise ApplicationError(code)
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ApplicationError(code)
    return value.strip()


def _choice(item):
    required = {"id", "label", "provider", "base_url", "model"}
    allowed = required | {"effort", "api_key_env"}
    if not isinstance(item, dict) or not required <= item.keys() or item.keys() - allowed:
        raise ApplicationError("invalid_models_file")
    identity = _text(item["id"])
    if identity != item["id"] or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identity) is None:
        raise ApplicationError("invalid_model_id")
    label, provider = _text(item["label"]), _text(item["provider"])
    base_url = _text(item["base_url"], "invalid_endpoint")
    responses_endpoint(base_url)
    model, maximum = parse_model(item["model"])
    effort = item.get("effort")
    if "effort" in item and (not isinstance(effort, str) or effort not in EFFORTS):
        raise ApplicationError("invalid_effort")
    reference = item.get("api_key_env")
    if "api_key_env" in item and (not isinstance(reference, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", reference) is None):
        raise ApplicationError("invalid_model_credential_reference")
    return ModelChoice(identity, label, provider, base_url, model, effort, maximum, reference)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ApplicationError("duplicate_models_field")
        result[key] = value
    return result


def _invalid_number(value):
    raise ApplicationError("invalid_models_file")


def _read_models(path):
    try:
        descriptor = os.open(Path(path), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
                raise ApplicationError("invalid_models_file")
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ApplicationError("invalid_models_file")
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_invalid_number)
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
        raise ApplicationError("invalid_models_file") from None


def load_choices(args, environ=None) -> list[ModelChoice]:
    environ = os.environ if environ is None else environ
    path = getattr(args, "models_file", None)
    if path is not None:
        if getattr(args, "effort", None) is not None:
            raise ApplicationError("models_file_effort_conflict")
        document = _read_models(path)
        if not isinstance(document, dict) or set(document) != {"version", "models"} or type(document["version"]) is not int or document["version"] != 1:
            raise ApplicationError("invalid_models_file")
        models = document["models"]
        if not isinstance(models, list) or not models:
            raise ApplicationError("empty_model_choices")
        choices = [_choice(item) for item in models]
        if len({item.id for item in choices}) != len(choices):
            raise ApplicationError("duplicate_model_id")
        return choices
    model = getattr(args, "model", None) or environ.get("MODEL")
    if "DSH_BASE_URL" not in environ:
        raise ApplicationError("invalid_endpoint")
    if model is None:
        raise ApplicationError("invalid_model")
    item = {"id": "environment", "label": "环境连接", "provider": "Responses", "base_url": environ.get("DSH_BASE_URL"), "model": model}
    effort = getattr(args, "effort", None) or environ.get("EFFORT")
    if effort is not None:
        item["effort"] = effort
    if "DSH_API_KEY" in environ:
        item["api_key_env"] = "DSH_API_KEY"
    return [_choice(item)]


def resolve_api_key(choice, environ=None):
    if choice.api_key_env is None:
        return None
    environ = os.environ if environ is None else environ
    value = environ.get(choice.api_key_env)
    if not isinstance(value, str) or not value:
        raise ApplicationError("missing_model_credential")
    if not value.isascii() or not value.isprintable() or any(char.isspace() for char in value):
        raise ApplicationError("invalid_auth_token")
    return value
