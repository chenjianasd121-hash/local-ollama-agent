"""Calculator and city weather handlers exposed by the local Agent."""

import ast
from datetime import date as Date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException, localcontext
from http.client import HTTPException
import json
import math
import operator
import re
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ToolInputError(ValueError):
    """The caller can correct these arguments and try again."""


class ToolExecutionError(RuntimeError):
    """The tool did not obtain a result."""


_ARITHMETIC = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_DECIMAL_LITERAL = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_MAX_MAGNITUDE = Decimal("1e24")
_MIN_MAGNITUDE = Decimal("1e-24")
_MATH_TRANSLATION = str.maketrans({"×": "*", "÷": "/", "−": "-", "^": "**"})


def calculate(expression: str) -> dict:
    """Evaluate bounded decimal arithmetic without executing model-supplied code."""
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 160:
        raise ToolInputError("请输入 160 字符以内的算式。")

    source = unicodedata.normalize("NFKC", expression).translate(_MATH_TRANSLATION).strip()
    if not re.fullmatch(r"[.0-9eE+*/() \t-]+", source):
        raise ToolInputError("计算器支持数字、括号、加减乘除和整数次幂。")

    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, ValueError) as error:
        raise ToolInputError("算式格式不正确，请检查数字、括号和运算符。") from error
    if sum(1 for _ in ast.walk(tree)) > 64:
        raise ToolInputError("算式的步骤太多，请拆成几次计算。")

    try:
        with localcontext() as context:
            context.prec = 32
            value = _evaluate(tree.body, source)
    except DecimalException as error:
        raise ToolInputError("算式无法计算，请检查除数和运算范围。") from error

    exact = format(value, "f")
    if "." in exact:
        exact = exact.rstrip("0").rstrip(".")
    result = int(value) if value == value.to_integral_value() else float(value)
    return {"expression": expression.strip(), "result": result, "result_text": "0" if value.is_zero() else exact}


def _evaluate(node: ast.AST, source: str) -> Decimal:
    if isinstance(node, ast.Constant):
        literal = ast.get_source_segment(source, node)
        if not literal or not _DECIMAL_LITERAL.fullmatch(literal):
            raise ToolInputError("请输入十进制数字。")
        value = Decimal(literal)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        operand = _evaluate(node.operand, source)
        value = operand.copy_negate() if isinstance(node.op, ast.USub) else operand
    elif isinstance(node, ast.BinOp) and type(node.op) in _ARITHMETIC:
        left, right = _evaluate(node.left, source), _evaluate(node.right, source)
        if isinstance(node.op, ast.Div) and right.is_zero():
            raise ToolInputError("除数不能为零。")
        if isinstance(node.op, ast.Pow) and (abs(right) > 20 or right != right.to_integral_value()):
            raise ToolInputError("幂的指数必须是 −20 到 20 的整数。")
        value = _ARITHMETIC[type(node.op)](left, right)
    else:
        raise ToolInputError("计算器支持数字、括号、加减乘除和整数次幂。")

    if value.is_zero():
        return Decimal(0)
    if not _MIN_MAGNITUDE <= value.copy_abs() <= _MAX_MAGNITUDE:
        raise ToolInputError("计算值超出支持的范围。")
    return value


_GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_SOURCE_URL = "https://open-meteo.com/"
_REQUEST_TIMEOUT = 8
_MAX_WEATHER_BYTES = 64 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _weather_json(endpoint: str, parameters: dict) -> dict:
    if endpoint not in (_GEOCODING_URL, _FORECAST_URL):
        raise ToolExecutionError("天气服务地址未获授权。")

    request = Request(f"{endpoint}?{urlencode(parameters)}", headers={"Accept": "application/json"})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=_REQUEST_TIMEOUT) as response:
            content = response.read(_MAX_WEATHER_BYTES + 1)
        if len(content) > _MAX_WEATHER_BYTES:
            raise ToolExecutionError("天气服务响应超出大小限制。")
        payload = json.loads(content)
    except HTTPError as error:
        error.close()
        if error.code == 429:
            raise ToolExecutionError("天气服务已限流，请稍后重试。") from error
        raise ToolExecutionError(f"天气服务暂不可用（HTTP {error.code}）。") from error
    except (URLError, OSError, HTTPException) as error:
        raise ToolExecutionError("无法连接天气服务，请检查网络后重试。") from error
    except (ValueError, RecursionError) as error:
        raise ToolExecutionError("天气服务返回了无法解析的数据。") from error

    if not isinstance(payload, dict) or payload.get("error"):
        raise ToolExecutionError("天气服务未返回有效数据。")
    return payload


def _location_name(value: str) -> str:
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value).strip()
    if not value or len(value) > 64 or not any(char.isalpha() for char in value):
        return ""
    if any(not (unicodedata.category(char).startswith(("L", "M")) or char in " .,-'’·") for char in value):
        return ""
    return value


def _bounded_number(value, minimum, maximum):
    if type(value) in (int, float) and minimum <= value <= maximum and math.isfinite(value):
        return value
    return None


def query_weather(city: str, date: str) -> dict:
    """Look up daily city forecasts on Open-Meteo and filter the date locally."""
    city = _location_name(city)
    if len(city) < 2:
        raise ToolInputError("请输入城市名称。重名城市可附上省份或国家。")
    if not isinstance(date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
        raise ToolInputError("日期应使用 YYYY-MM-DD 格式。")
    try:
        requested_day = Date.fromisoformat(date)
    except ValueError as error:
        raise ToolInputError("请输入有效的公历日期。") from error
    today_utc = datetime.now(timezone.utc).date()
    if not today_utc - timedelta(days=1) <= requested_day <= today_utc + timedelta(days=7):
        raise ToolInputError("天气查询支持目的地当地今天起的 7 天预报。")

    if city.endswith("市") and len(city) >= 3 and all("\u3400" <= char <= "\u9fff" for char in city):
        city = city[:-1]
    geocoding = _weather_json(_GEOCODING_URL, {"name": city, "count": 1, "language": "zh"})
    locations = geocoding.get("results", [])
    if not locations:
        raise ToolInputError("没有找到该城市，请补充省份或国家后重试。")
    if not isinstance(locations, list) or not isinstance(locations[0], dict):
        raise ToolExecutionError("天气服务返回的城市数据不完整。")
    location = locations[0]
    latitude = _bounded_number(location.get("latitude"), -90, 90)
    longitude = _bounded_number(location.get("longitude"), -180, 180)
    resolved_name = _location_name(location.get("name"))
    if latitude is None or longitude is None or not resolved_name:
        raise ToolExecutionError("天气服务返回的城市数据不完整。")

    data = _weather_json(_FORECAST_URL, {
        "latitude": round(latitude, 3),
        "longitude": round(longitude, 3),
        "timezone": "auto",
        "forecast_days": 7,
        "daily": "temperature_2m_min,temperature_2m_max,precipitation_probability_max,weather_code",
        "current": "temperature_2m",
        "temperature_unit": "celsius",
    })
    daily = data.get("daily")
    local_timezone = data.get("timezone")
    if not isinstance(daily, dict):
        raise ToolExecutionError("天气服务返回的预报数据不完整。")
    if not isinstance(local_timezone, str) or not re.fullmatch(r"[a-zA-Z0-9_+/-]{1,64}", local_timezone):
        raise ToolExecutionError("天气服务返回的预报数据不完整。")
    dates = daily.get("time")
    if not isinstance(dates, list) or not dates:
        raise ToolExecutionError("天气服务没有返回有效的预报日期。")
    if date not in dates:
        raise ToolInputError("该日期超出目的地可用的 7 天预报范围。")
    index = dates.index(date)

    def day_value(key, minimum, maximum):
        items = daily.get(key)
        if isinstance(items, list) and index < len(items):
            return _bounded_number(items[index], minimum, maximum)
        return None

    minimum = day_value("temperature_2m_min", -100, 70)
    maximum = day_value("temperature_2m_max", -100, 70)
    if minimum is None or maximum is None or minimum > maximum:
        raise ToolExecutionError("所选日期的最高温或最低温暂不可用。")

    result = {
        "city": resolved_name,
        "administrative_area": _location_name(location.get("admin1")),
        "country": _location_name(location.get("country")),
        "date": date,
        "timezone": local_timezone,
        "temperature_min_c": minimum,
        "temperature_max_c": maximum,
        "precipitation_probability_max_percent": day_value("precipitation_probability_max", 0, 100),
        "weather_code": day_value("weather_code", 0, 99),
        "source": "Open-Meteo",
        "source_url": _SOURCE_URL,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    current = data.get("current")
    if isinstance(current, dict):
        time = current.get("time")
        temperature = _bounded_number(current.get("temperature_2m"), -100, 70)
        if temperature is not None and isinstance(time, str) and re.fullmatch(f"{date}T[0-9]{{2}}:[0-9]{{2}}", time):
            result.update(current_temperature_c=temperature, current_time_local=time)
    return result
