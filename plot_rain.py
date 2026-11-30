from datetime import datetime, timedelta
import json
import time

import numpy as np
import requests
from matplotlib.backends.backend_agg import FigureCanvasAgg as FigureCanvas
from matplotlib.figure import Figure
from matplotlib.pyplot import cm
from zoneinfo import ZoneInfo

# Constants
MM_TO_INCHES = 25.4

# Open-Meteo request settings. Without an explicit timeout a stalled API hangs
# the whole run until something upstream gives up.
TIMEOUT = (10, 60)  # (connect, read) seconds
MAX_ATTEMPTS = 4
BACKOFF = 5  # seconds, doubled after each failed attempt

# Text sections accumulated by print_section, republished in rain.json so the
# web page can show the same summary that goes to stdout.
report_sections = []


def fetch_json(url, params, what):
    """GET url and return parsed JSON, retrying on timeouts and server errors."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = requests.get(url, params=params, timeout=TIMEOUT)
            if response.status_code != 200:
                raise requests.exceptions.HTTPError(
                    f"HTTP {response.status_code}", response=response
                )
            return response.json()
        except (requests.exceptions.RequestException, ValueError) as e:
            # 4xx (other than 429) means our request is wrong; retrying won't help.
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status is not None and 400 <= status < 500 and status != 429:
                raise
            if attempt == MAX_ATTEMPTS:
                raise
            delay = BACKOFF * 2 ** (attempt - 1)
            print(
                f"  {what}: attempt {attempt}/{MAX_ATTEMPTS} failed ({e}); "
                f"retrying in {delay}s"
            )
            time.sleep(delay)


def print_section(label, times, unit, total=None, extra_lines=()):
    """Print a header covering the full range, then only the rows with rain.

    `times` is a list of (timestamp, mm) pairs spanning the whole period; rows
    with no precipitation are omitted, so the header carries the full extent.
    Each section is also recorded in `report_sections` for the web page, so the
    stdout text and the published text cannot drift apart.
    """
    count = f"{len(times)} {unit}" + ("" if len(times) == 1 else "s")
    span = f"{times[0][0]} - {times[-1][0]}, {count}" if times else "empty"
    heading = f"{label} ({span})"

    lines = [
        f"{timestamp}: {mm:.1f} mm ({mm/MM_TO_INCHES:.2f} inches)"
        for timestamp, mm in times
        if mm
    ]
    if total is None:
        total = sum(mm for _, mm in times)
    lines.append(f"Total: {total:.1f} mm ({total/MM_TO_INCHES:.2f} inches)")
    lines.extend(extra_lines)

    print(f"\n{heading}:")
    for line in lines:
        print(f"  {line}")

    report_sections.append({"heading": heading, "lines": lines})

start = datetime(1981, 8, 1)
stop = datetime.today()
latitude = 37.708923
longitude = -122.060333

# Fetch rainfall data from Open-Meteo
print("Fetching historical data from Open-Meteo...")
# Use historical API for data up to 2 days ago
historical_end = stop - timedelta(days=2)
url = "https://archive-api.open-meteo.com/v1/archive"
params = {
    "latitude": latitude,
    "longitude": longitude,
    "start_date": start.strftime("%Y-%m-%d"),
    "end_date": historical_end.strftime("%Y-%m-%d"),
    "daily": "precipitation_sum",
    "timezone": "America/Los_Angeles",
    "precipitation_unit": "mm"
}

api_data = fetch_json(url, params, "historical archive")

# Build a dictionary mapping date strings to precipitation values
date_strings = api_data['daily']['time']
precipitation = api_data['daily']['precipitation_sum']
data = {date_strings[i]: precipitation[i] for i in range(len(date_strings))}

print(f"Fetched {len(data)} days of historical data")

# Fetch recent data from forecast API (past 7 days)
print("Fetching recent data from forecast API...")
forecast_url = "https://api.open-meteo.com/v1/forecast"
forecast_params = {
    "latitude": latitude,
    "longitude": longitude,
    "past_days": 7,
    "forecast_days": 0,
    "daily": "precipitation_sum",
    "timezone": "America/Los_Angeles",
    "precipitation_unit": "mm"
}

forecast_data = fetch_json(forecast_url, forecast_params, "recent daily")

# Add recent data to the dictionary (will overwrite any overlapping dates)
forecast_dates = forecast_data['daily']['time']
forecast_precip = forecast_data['daily']['precipitation_sum']
for i in range(len(forecast_dates)):
    data[forecast_dates[i]] = forecast_precip[i]

# Fetch hourly data for today
print("Fetching hourly data for today...")
hourly_params = {
    "latitude": latitude,
    "longitude": longitude,
    "past_hours": 48,  # Get enough hours to cover full current day
    "forecast_hours": 0,  # No forecast data
    "hourly": "precipitation",
    "timezone": "America/Los_Angeles",
    "precipitation_unit": "mm"
}

hourly_data = fetch_json(forecast_url, hourly_params, "hourly today")

# Calculate today's precipitation from hourly data (only actual observations, not forecasts)
today_str = stop.strftime("%Y-%m-%d")
hourly_times = hourly_data['hourly']['time']
hourly_precip = hourly_data['hourly']['precipitation']

# Get current hour in America/Los_Angeles timezone
la_tz = ZoneInfo("America/Los_Angeles")
current_hour = datetime.now(la_tz).hour

today_total = 0.0

for i in range(len(hourly_times)):
    hour_time = hourly_times[i]
    if hour_time.startswith(today_str):
        # Extract hour from the time string (format: "YYYY-MM-DDTHH:MM")
        hour = int(hour_time.split('T')[1].split(':')[0])

        # Only include hours that have already passed
        if hour <= current_hour:
            precip = hourly_precip[i] if hourly_precip[i] is not None else 0.0
            today_total += precip

if today_total > 0:
    data[today_str] = today_total

print_section(
    "Recent hourly data from forecast API",
    [(hourly_times[i], hourly_precip[i] or 0.0) for i in range(len(hourly_times))],
    "hour",
    extra_lines=[
        f"Total so far today ({today_str}): "
        f"{today_total:.1f} mm ({today_total/MM_TO_INCHES:.2f} inches)"
    ],
)

print(f"\nTotal data points: {len(data)}")
print_section(
    "Recent daily data from forecast API",
    [(forecast_dates[i], forecast_precip[i] or 0.0) for i in range(len(forecast_dates))],
    "day",
)

# Fetch 16-day precipitation forecast
print("\nFetching 16-day precipitation forecast...")
forecast_precip_params = {
    "latitude": latitude,
    "longitude": longitude,
    "daily": "precipitation_sum",
    "forecast_days": 16,
    "timezone": "America/Los_Angeles",
    "precipitation_unit": "mm"
}

forecast_precip_data = fetch_json(
    forecast_url, forecast_precip_params, "16-day forecast"
)

forecast_days = forecast_precip_data['daily']['time']
forecast_amounts = forecast_precip_data['daily']['precipitation_sum']
forecast_total = 0.0
forecast_cumulative = []  # Store cumulative forecast starting from current total
# Accumulate over every day, including dry ones, since this feeds the chart.
for i in range(len(forecast_days)):
    forecast_total += forecast_amounts[i] if forecast_amounts[i] else 0.0
    forecast_cumulative.append(forecast_total)

print_section(
    "16-day precipitation forecast",
    [(forecast_days[i], forecast_amounts[i] or 0.0) for i in range(len(forecast_days))],
    "day",
    total=forecast_total,
)

# Calculate water years (Aug 1 to Jul 31)
years = np.arange(
    start.year + (start.month >= 8),
    stop.year + 1 + (stop.month >= 8)
)

# Calculate cumulative precipitation for each water year
cprcp = {}
water_year_dates = {}  # Store dates for each water year
for year in years:
    year_start = datetime(year - 1, 8, 1)
    year_end = datetime(year, 8, 1)

    # Collect precipitation for all days in this water year
    year_precip = []
    year_dates = []
    current_date = year_start

    while current_date < year_end:
        # Don't include future dates
        if current_date > stop:
            break

        date_str = current_date.strftime("%Y-%m-%d")
        precip_value = data.get(date_str, 0.0)
        if precip_value is None:
            precip_value = 0.0

        # Handle leap year: add Feb 29 precipitation to Feb 28
        if current_date.month == 2 and current_date.day == 29:
            # Add Feb 29 to the previous day (Feb 28) and skip this day
            year_precip[-1] += precip_value
        else:
            year_precip.append(precip_value)
            year_dates.append(date_str)

        current_date += timedelta(days=1)

    cs = np.nancumsum(year_precip)
    if len(cs) > 0:
        cprcp[year] = cs
        water_year_dates[year] = year_dates

years = sorted(list(cprcp.keys()))
colors = cm.rainbow(np.linspace(0, 1, len(years)))

# Calculate percentiles for current year
day_num = len(cprcp[years[-1]]) - 1
so_far_this_year = cprcp[years[-1]][day_num]
previous_years_this_date = [cprcp[year][day_num] for year in years[:-1] if day_num < len(cprcp[year])]
previous_years_end_of_year = [cprcp[year][-1] for year in years[:-1]]
frac = np.nanmean(previous_years_this_date < so_far_this_year)
fracyear = np.nanmean(previous_years_end_of_year < so_far_this_year)

# Generate PNG chart
fig = Figure(figsize=(10, 8))
canvas = FigureCanvas(fig)
ax = fig.add_subplot(111)

for year, c in zip(years, colors):
    lw = 2.0 if year == years[-1] else 0.5
    ax.step(
        np.arange(len(cprcp[year])),
        cprcp[year] / MM_TO_INCHES,
        label=str(year),
        lw=lw,
        c=c
    )

ax.set_xticks([0, 31, 61, 92, 123, 151, 182, 212, 243, 273, 304, 334])
ax.set_xticklabels(
    ["Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul"]
)
ax.legend(fontsize=6)
ax.set_ylabel("cumulative inches")
ax.set_xlim(0, 365)
ax.set_title(
    f"Castro Valley, CA: Cumulative Rainfall by Water Year\n"
    f"Current Date Percentile: {frac:.0%}   "
    f"End of Year Percentile: {fracyear:.0%}"
)
fig.tight_layout()
canvas.print_figure("rain.png", dpi=300)

# Prepare data for D3.js
output_data = {
    "title": "Castro Valley, CA\nCumulative Rainfall by Water Year",
    # Same text summary that went to stdout, for the web page's detail block.
    # Assembled here because the percentiles aren't known until now.
    "report": {
        "generated": datetime.now(la_tz).strftime("%Y-%m-%d %H:%M %Z"),
        "stats": [
            f"Season to date (observed): {so_far_this_year/MM_TO_INCHES:.2f} inches",
            f"Current date percentile: {frac:.0%}",
            f"End of year percentile: {fracyear:.0%}",
        ],
        "sections": report_sections,
    },
    "stats": {
        "currentDatePercentile": float(frac),
        "endOfYearPercentile": float(fracyear),
        "soFarThisYear": float(so_far_this_year / MM_TO_INCHES),
        "dayNumber": int(day_num)
    },
    "years": []
}

for year, color in zip(years, colors):
    year_data = {
        "year": int(year),
        "isCurrentYear": bool(year == years[-1]),
        "color": f"rgb({int(color[0]*255)}, {int(color[1]*255)}, {int(color[2]*255)})",
        "data": [
            {
                "day": int(i),
                "date": water_year_dates[year][i],
                "cumulative": float(val / MM_TO_INCHES)
            }
            for i, val in enumerate(cprcp[year])
        ]
    }

    # Add forecast data for current year
    if year == years[-1]:
        current_cumulative = cprcp[year][-1] / MM_TO_INCHES
        current_day = len(cprcp[year]) - 1
        year_data["forecast"] = [
            {
                "day": int(current_day + i + 1),
                "date": forecast_days[i],
                "cumulative": float(current_cumulative + forecast_cumulative[i] / MM_TO_INCHES)
            }
            for i in range(len(forecast_days))
            if current_day + i + 1 < 365  # Don't go past end of water year
        ]

    output_data["years"].append(year_data)

# Write JSON file
with open("rain.json", "w") as f:
    json.dump(output_data, f, indent=2)

print(f"Generated rain.json with data for {len(years)} years")
