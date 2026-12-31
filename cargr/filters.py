"""Filter-schema derivation and request validation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .exceptions import FilterValidationError
from .models import Facet, FacetOption, FiltersResponse, ModelsResponse
from .vehicle_types import VehicleTypeConfig

_NUMERIC_RE = re.compile(r"^(?:\d+(?:\.\d+)?)$")
_TRUE_VALUES = {"1", "true", "t", "yes", "y", "on"}
_FALSE_VALUES = {"0", "false", "f", "no", "n", "off"}


@dataclass
class ParamRule:
    name: str
    facet_name: str
    kind: str
    allowed: set[str] | None = None
    case_map: dict[str, str] | None = None
    multi: bool = False
    bound: str | None = None
    facet_label: str | None = None
    facet_input: str | None = None


def _flatten_options(options: list[FacetOption] | None, result: list[FacetOption] | None = None) -> list[FacetOption]:
    result = result if result is not None else []
    for option in options or []:
        result.append(option)
        if option.children:
            _flatten_options(option.children, result)
    return result


def _option_value_map(options: list[FacetOption] | None) -> tuple[set[str], dict[str, str]]:
    values = {o.value for o in _flatten_options(options)}
    case_map: dict[str, str] = {}
    ambiguous: set[str] = set()
    for value in values:
        low = value.lower()
        if low in case_map and case_map[low] != value:
            ambiguous.add(low)
        else:
            case_map[low] = value
    for low in ambiguous:
        case_map.pop(low, None)
    return values, case_map


def build_param_rules(
    filters_response: FiltersResponse,
    vehicle_config: VehicleTypeConfig,
) -> tuple[dict[str, ParamRule], dict[str, str]]:
    rules: dict[str, ParamRule] = {}
    for facet in filters_response.facets:
        if facet.input == "text":
            for param in facet.accepts:
                rules[param] = ParamRule(
                    name=param, facet_name=facet.name, kind="text", multi=False,
                    facet_label=facet.label,
                )
            continue
        if facet.input == "boolean":
            for param in facet.accepts:
                rules[param] = ParamRule(
                    name=param, facet_name=facet.name, kind="bool", multi=False,
                    facet_label=facet.label,
                )
            continue
        if facet.input == "range":
            for param in facet.accepts:
                if param.endswith("-to") or param.endswith("-from"):
                    bound = "to" if param.endswith("-to") else "from"
                    kind = "range_bound"
                else:
                    # car.gr also accepts the bare base parameter as an exact
                    # value (for example price=10000 or doors=5).
                    bound = None
                    kind = "numeric"
                rules[param] = ParamRule(
                    name=param, facet_name=facet.name, kind=kind,
                    multi=False, bound=bound, facet_label=facet.label,
                )
            continue
        if facet.input == "grouped":
            for param in facet.accepts:
                kind = "bool" if param.replace("_", "-") == "with-vat" else "numeric"
                rules[param] = ParamRule(
                    name=param, facet_name=facet.name, kind=kind, multi=False,
                    facet_label=facet.label,
                )
            continue
        if facet.input == "make_model":
            values, case_map = _option_value_map(facet.options)
            rules["make"] = ParamRule(
                name="make", facet_name=facet.name, kind="make", allowed=values,
                case_map=case_map, multi=False, facet_label=facet.label,
                facet_input=facet.input,
            )
            rules["model"] = ParamRule(
                name="model", facet_name=facet.name, kind="model", multi=False,
                facet_label=facet.label, facet_input=facet.input,
            )
            continue
        if facet.input == "category":
            allowed, case_map = _option_value_map(facet.options)
            allowed.add(str(vehicle_config.category_id))
            case_map[str(vehicle_config.category_id).lower()] = str(vehicle_config.category_id)
            for param in facet.accepts:
                # The upstream API accepts repeated category values (for
                # example the root category plus a selected body subtype), so
                # allow repeats here even though the facet widget is single-select.
                rules[param] = ParamRule(
                    name=param, facet_name=facet.name, kind="option", allowed=allowed,
                    case_map=case_map, multi=True, facet_label=facet.label,
                    facet_input=facet.input,
                )
            continue
        if facet.input == "postcode_distance":
            distance_values, distance_case = _option_value_map(facet.options)
            rules["postcode"] = ParamRule(
                name="postcode", facet_name=facet.name, kind="postcode", multi=False,
                facet_label=facet.label, facet_input=facet.input,
            )
            rules["distance"] = ParamRule(
                name="distance", facet_name=facet.name, kind="distance",
                allowed=distance_values, case_map=distance_case, multi=False,
                facet_label=facet.label, facet_input=facet.input,
            )
            continue

        # Generic select facets
        values, case_map = _option_value_map(facet.options)
        for param in facet.accepts:
            if facet.name == "media_types" and param == "hi":
                # Legacy car.gr alias for "has photos" (hi=1).
                rules[param] = ParamRule(
                    name=param, facet_name=facet.name, kind="bool",
                    multi=False, facet_label=facet.label,
                )
                continue
            if not values and facet.options is None:
                # Free-text facet (e.g. bikes feature_tags has no searchables).
                rules[param] = ParamRule(
                    name=param, facet_name=facet.name, kind="text",
                    multi=facet.multi, facet_label=facet.label,
                )
            else:
                rules[param] = ParamRule(
                    name=param, facet_name=facet.name, kind="option",
                    allowed=values, case_map=case_map, multi=facet.multi,
                    facet_label=facet.label, facet_input=facet.input,
                )

    alias_map: dict[str, str] = {}
    for param in rules:
        normalized = param.strip().lower().replace("_", "-")
        alias_map.setdefault(normalized, param)
    if "withprice" in rules:
        # Common spelling when reading the raw facet name "with_price".
        alias_map.setdefault("with-price", "withprice")
    return rules, alias_map


def parse_filters_json(filters_json: str | None) -> list[tuple[str, str]]:
    if not filters_json:
        return []
    try:
        parsed = json.loads(filters_json)
    except Exception as exc:
        raise FilterValidationError(
            [{"param": "filters_json", "code": "invalid_json", "message": f"filters_json is not valid JSON: {exc}"}]
        ) from exc
    if not isinstance(parsed, dict):
        raise FilterValidationError(
            [{"param": "filters_json", "code": "invalid_type", "message": "filters_json must be a JSON object."}]
        )
    pairs: list[tuple[str, str]] = []
    for key, value in parsed.items():
        if value is None:
            continue
        values = value if isinstance(value, list) else [value]
        for entry in values:
            if isinstance(entry, (dict, list)):
                raise FilterValidationError(
                    [{
                        "param": str(key),
                        "code": "invalid_filters_json_value",
                        "message": f"Filter {key!r} values must be strings, numbers, booleans or arrays of them.",
                    }]
                )
            if isinstance(entry, bool):
                rendered = "true" if entry else "false"
            elif entry is None:
                continue
            else:
                rendered = str(entry)
            pairs.append((str(key), rendered))
    return pairs


def _numeric_value(value: str) -> float | None:
    if not _NUMERIC_RE.match(value):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _bool_value(value: str) -> str | None:
    low = value.strip().lower()
    if low in _TRUE_VALUES:
        return "1"
    if low in _FALSE_VALUES:
        return "0"
    return None


async def validate_filters(
    raw_pairs: list[tuple[str, str]],
    *,
    filters_response: FiltersResponse,
    vehicle_config: VehicleTypeConfig,
    models_loader: Callable[[str], Awaitable[ModelsResponse]] | None = None,
) -> dict[str, list[str]]:
    rules, alias_map = build_param_rules(filters_response, vehicle_config)
    errors: list[dict[str, Any]] = []
    gathered: dict[str, list[str]] = {}

    for raw_key, raw_value in raw_pairs:
        key = str(raw_key).strip()
        if not key:
            errors.append({"param": key, "code": "empty_param", "message": "Filter name cannot be empty."})
            continue
        canonical = key if key in rules else None
        if canonical is None:
            normalized = key.lower().replace("_", "-")
            canonical = alias_map.get(normalized)
        if canonical is None:
            errors.append({
                "param": key,
                "code": "unknown_filter",
                "message": (
                    f"Unknown filter parameter {key!r}. Fetch the filters schema for "
                    f"/api/v2/{vehicle_config.id.value}/filters to see accepted parameters."
                ),
            })
            continue
        value = str(raw_value).strip()
        if value == "":
            errors.append({
                "param": canonical,
                "code": "empty_value",
                "message": f"Filter {canonical!r} cannot be empty.",
            })
            continue
        gathered.setdefault(canonical, []).append(value)

    validated: dict[str, list[str]] = {}
    deferred_models: list[str] = []

    for param, raw_values in gathered.items():
        rule = rules[param]
        values: list[str] = []
        for value in raw_values:
            if value not in values:
                values.append(value)

        output_values: list[str] = []
        for value in values:
            if rule.kind in {"option", "make"}:
                allowed = rule.allowed or set()
                if value in allowed:
                    resolved = value
                else:
                    resolved = (rule.case_map or {}).get(value.lower())
                if resolved is None and rule.kind == "option":
                    # Allow true/false as convenient aliases for boolean-like
                    # option facets whose upstream values are "1"/"0" or "t"/"f".
                    low = value.lower()
                    if low in _TRUE_VALUES:
                        candidates = ("1", "t", "true")
                    elif low in _FALSE_VALUES:
                        candidates = ("0", "f", "false")
                    else:
                        candidates = ()
                    for candidate in candidates:
                        if candidate in allowed:
                            resolved = candidate
                            break
                if resolved is None:
                    hint = ""
                    if rule.kind == "make":
                        hint = f" Use /api/v2/{vehicle_config.id.value}/makes to list valid make ids."
                    errors.append({
                        "param": param,
                        "code": "invalid_value",
                        "message": f"Invalid value {value!r} for filter {param!r} ({rule.facet_label or rule.facet_name}).{hint}",
                    })
                    continue
                output_values.append(resolved)
            elif rule.kind == "model":
                if not value.isdigit():
                    errors.append({
                        "param": param,
                        "code": "invalid_value",
                        "message": f"Model id must be numeric, got {value!r}.",
                    })
                    continue
                deferred_models.append(value)
                output_values.append(value)
            elif rule.kind == "range_bound":
                number = _numeric_value(value)
                if number is None:
                    errors.append({
                        "param": param,
                        "code": "invalid_range_value",
                        "message": f"Filter {param!r} expects a non-negative number, got {value!r}.",
                    })
                    continue
                if number < 0:
                    errors.append({
                        "param": param,
                        "code": "invalid_range_value",
                        "message": f"Filter {param!r} must be non-negative.",
                    })
                    continue
                output_values.append(value)
            elif rule.kind == "bool":
                rendered = _bool_value(value)
                if rendered is None:
                    errors.append({
                        "param": param,
                        "code": "invalid_boolean",
                        "message": f"Filter {param!r} expects a boolean (true/false/1/0), got {value!r}.",
                    })
                    continue
                output_values.append(rendered)
            elif rule.kind == "postcode":
                if not (value.isdigit() and len(value) == 5):
                    errors.append({
                        "param": param,
                        "code": "invalid_postcode",
                        "message": f"Postcode must be 5 digits, got {value!r}.",
                    })
                    continue
                output_values.append(value)
            elif rule.kind == "distance":
                number = _numeric_value(value)
                if number is None or number <= 0:
                    errors.append({
                        "param": param,
                        "code": "invalid_distance",
                        "message": f"Distance must be a positive number of metres, got {value!r}.",
                    })
                    continue
                output_values.append(value)
            elif rule.kind == "numeric":
                number = _numeric_value(value)
                if number is None:
                    errors.append({
                        "param": param,
                        "code": "invalid_number",
                        "message": f"Filter {param!r} expects a non-negative number, got {value!r}.",
                    })
                    continue
                output_values.append(value)
            elif rule.kind == "text":
                if len(value) > 300:
                    errors.append({
                        "param": param,
                        "code": "invalid_text",
                        "message": f"Filter {param!r} is too long (maximum 300 characters).",
                    })
                    continue
                output_values.append(value)
            else:  # pragma: no cover - defensive
                output_values.append(value)

        # Deduplicate after canonicalisation (for example "Used" and "used").
        output_values = list(dict.fromkeys(output_values))
        if not rule.multi and len(output_values) > 1:
            errors.append({
                "param": param,
                "code": "multiple_values",
                "message": f"Filter {param!r} accepts a single value, got {len(output_values)}.",
            })
            continue
        if output_values:
            validated[param] = output_values

    # Range sanity: from <= to.
    for param in list(validated):
        rule = rules[param]
        if rule.kind != "range_bound":
            continue
        base = param.rsplit("-", 1)[0]
        low_values = validated.get(f"{base}-from")
        high_values = validated.get(f"{base}-to")
        if low_values and high_values:
            low = _numeric_value(low_values[0])
            high = _numeric_value(high_values[0])
            if low is not None and high is not None and low > high:
                errors.append({
                    "param": base,
                    "code": "invalid_range",
                    "message": f"Range for {base!r} is inverted: from={low_values[0]} > to={high_values[0]}.",
                })

    if "model" in gathered:
        if "make" not in validated:
            errors.append({
                "param": "model",
                "code": "missing_make",
                "message": (
                    "Filter 'model' requires 'make' as well. Use "
                    f"/api/v2/{vehicle_config.id.value}/makes and /makes/{{make_id}}/models to discover IDs."
                ),
            })
        elif deferred_models and not errors and models_loader is not None:
            make_id = validated["make"][0]
            models_response = await models_loader(make_id)
            allowed_models = {m.value for m in models_response.models}
            for model_id in deferred_models:
                if model_id not in allowed_models:
                    errors.append({
                        "param": "model",
                        "code": "invalid_value",
                        "message": (
                            f"Model id {model_id!r} does not belong to make {make_id!r} "
                            f"({models_response.make_name or 'unknown make'}). "
                            f"Use /api/v2/{vehicle_config.id.value}/makes/{make_id}/models."
                        ),
                    })

    if errors:
        raise FilterValidationError(errors)
    return validated
