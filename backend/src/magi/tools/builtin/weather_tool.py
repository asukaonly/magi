"""Weather queries using the current application locale and selected provider."""

from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool, unavailable
from magi_plugin_sdk.tools import ParameterType, ToolErrorCode, ToolParameter, ToolResult, ToolSchema


class WeatherTool(CapabilityTool):
    """Query weather for a specified location."""

    def _init_schema(self) -> None:
        """Initialize Schema"""
        self.schema = ToolSchema(
            name="weather",
            description=(
                "Query weather information for a specific location. "
                "Supports current weather and forecast queries.\n\n"
                "Configure provider settings via system-settings tool "
                "(for example: tool.weather.providers.qweather.api_key)."
            ),
            category="information",
            version="1.1.0",
            author="Magi Team",
            parameters=[
                ToolParameter(
                    name="location",
                    type=ParameterType.STRING,
                    description="Location to query. Can be city name or coordinates.",
                    required=True,
                ),
                ToolParameter(
                    name="lang",
                    type=ParameterType.STRING,
                    description="Language: 'zh' (Chinese) or 'en' (English). Defaults to the app language.",
                    required=False,
                    enum=["zh", "en"],
                ),
                ToolParameter(
                    name="mode",
                    type=ParameterType.STRING,
                    description="Query mode: 'current' for real-time weather, 'forecast' for multi-day forecast",
                    required=False,
                    default="current",
                    enum=["current", "forecast"],
                ),
                ToolParameter(
                    name="days",
                    type=ParameterType.INTEGER,
                    description="Forecast days when mode='forecast' (1-7)",
                    required=False,
                    default=3,
                    min_value=1,
                    max_value=7,
                ),
            ],
            examples=[
                {
                    "input": {"location": "Beijing"},
                    "output": "Returns current weather in Beijing",
                },
                {
                    "input": {"location": "Shanghai", "lang": "en"},
                    "output": "Returns weather in Shanghai (English)",
                },
                {
                    "input": {"location": "Hangzhou", "mode": "forecast", "days": 3},
                    "output": "Returns 3-day weather forecast in Hangzhou",
                },
            ],
            timeout=15,
            dangerous=False,
            effect_class="read_only",
            effect_replay_policy="read_only",
            tags=["weather", "information"],
            metadata={"search_terms": ["气温", "温度", "降水概率", "空气湿度", "风力", "天气预报", "temperature", "precipitation"]},
        )

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        if not parameters["location"].strip():
            return ToolResult(
                success=False, error="Provide a city name or coordinates.", error_code=ToolErrorCode.MISSING_LOCATION.value,
            )
        prepare = context.services.open_providers
        if prepare is None:
            return unavailable()
        plan = await prepare()
        if isinstance(plan, ToolResult):
            return plan
        return await plan.attempts[0].execute()
