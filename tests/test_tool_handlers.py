from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from agent_tool_handlers import calculate, query_weather, ToolExecutionError, ToolInputError


class CalculatorTests(unittest.TestCase):
    def test_decimal_arithmetic(self):
        self.assertEqual(calculate("（20.3 − 9.6）× 2")['result'], 21.4)
        self.assertEqual(calculate("4 ^ -2")['result_text'], "0.0625")
        self.assertEqual(calculate("2e1 / 4")['result'], 5)
        self.assertEqual(calculate("-0e9999")['result_text'], "0")

    def test_refuses_unsupported_or_unbounded_expressions(self):
        for expression in (
            "abs(1)", "1.__class__", "[1]", "1/0", "1//2", "2^21", "2^2.1",
            "1e25", "1e-25", "1e99999999", "1" + "+1" * 36, "0" * 161,
        ):
            with self.subTest(expression=expression), self.assertRaises(ToolInputError):
                calculate(expression)


class WeatherTests(unittest.TestCase):
    def setUp(self):
        today = datetime.now(timezone(timedelta(hours=8))).date()
        self.today = today.isoformat()
        self.tomorrow = (today + timedelta(days=1)).isoformat()
        self.geocoding = {"results": [{
            "name": "上海", "country": "中国", "admin1": "上海市",
            "latitude": 31.22222, "longitude": 121.45806,
        }]}
        self.forecast = {
            "timezone": "Asia/Shanghai",
            "daily": {
                "time": [self.today, self.tomorrow],
                "temperature_2m_min": [5, 7.3],
                "temperature_2m_max": [9.6, 10.2],
                "precipitation_probability_max": [0, None],
                "weather_code": [0, 3],
            },
            "current": {"time": self.today + "T13:15", "temperature_2m": 8.8},
        }

    @patch("agent_tool_handlers.build_opener")
    def test_sends_only_forecast_parameters_to_fixed_endpoints(self, build_opener):
        opener = build_opener.return_value
        opener.open.side_effect = [BytesIO(json.dumps(body).encode()) for body in (self.geocoding, self.forecast)]

        result = query_weather("上海市", self.tomorrow)

        requests = [urlsplit(call.args[0].full_url) for call in opener.open.call_args_list]
        geocoding, forecast = requests
        self.assertEqual((geocoding.scheme, geocoding.hostname), ("https", "geocoding-api.open-meteo.com"))
        self.assertEqual((forecast.scheme, forecast.hostname), ("https", "api.open-meteo.com"))
        self.assertEqual(parse_qs(geocoding.query)["name"], ["上海"])
        self.assertEqual(parse_qs(forecast.query)["latitude"], ["31.222"])
        self.assertNotIn(self.tomorrow, forecast.query)
        self.assertEqual(result["date"], self.tomorrow)
        self.assertEqual(result["temperature_min_c"], 7.3)
        self.assertEqual(result["temperature_max_c"], 10.2)
        self.assertIsNone(result["precipitation_probability_max_percent"])
        self.assertNotIn("current_temperature_c", result)

    @patch("agent_tool_handlers._weather_json")
    def test_today_includes_current_temperature_and_zero_precipitation(self, weather_json):
        weather_json.side_effect = [self.geocoding, self.forecast]
        result = query_weather("Shanghai", self.today)
        self.assertEqual(result["current_temperature_c"], 8.8)
        self.assertEqual(result["current_time_local"], self.today + "T13:15")
        self.assertEqual(result["precipitation_probability_max_percent"], 0)
        self.assertEqual(result["source"], "Open-Meteo")

    @patch("agent_tool_handlers._weather_json")
    def test_invalid_city_or_date_never_reaches_provider(self, weather_json):
        for city, date in (("https://127.0.0.1/", self.today), ("上海", "2026-02-30"), ("上海", "2024-01-01")):
            with self.subTest(city=city, date=date), self.assertRaises(ToolInputError):
                query_weather(city, date)
        weather_json.assert_not_called()

    @patch("agent_tool_handlers._weather_json")
    def test_no_forecast_for_requested_local_calendar_date(self, weather_json):
        self.forecast["daily"]["time"] = [self.today]
        weather_json.side_effect = [self.geocoding, self.forecast]
        with self.assertRaisesRegex(ToolInputError, "7 天预报范围"):
            query_weather("上海", self.tomorrow)

    @patch("agent_tool_handlers.build_opener")
    def test_upstream_failure_is_a_tool_error(self, build_opener):
        opener = build_opener.return_value
        opener.open.side_effect = HTTPError("https://geocoding-api.open-meteo.com/v1/search", 429, "test", {}, BytesIO())
        with self.assertRaisesRegex(ToolExecutionError, "已限流"):
            query_weather("上海", self.today)


if __name__ == "__main__":
    unittest.main()
