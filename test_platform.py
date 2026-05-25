import json
import pytest
from datetime import datetime, timedelta
from typing import Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch

from fare_intel_platform.config import PlatformConfig
from fare_intel_platform.schemas import FareRecord
from fare_intel_platform.parser import HTMLFareParser, reconcile_html_with_api
from fare_intel_platform.validator import DataValidationEngine, ValidationReport
from fare_intel_platform.client import ResilientAPIClient, APITimeoutError


# ──── 1. CONFIGURATION TESTS ────
def test_config_loading():
    config = PlatformConfig(
        HTTP_TIMEOUT=15.0,
        HTTP_MAX_RETRIES=2,
        BROWSER_HEADLESS=True,
        REDIS_URL="redis://test-redis:6379/1"
    )
    assert config.HTTP_TIMEOUT == 15.0
    assert config.HTTP_MAX_RETRIES == 2
    assert config.BROWSER_HEADLESS is True
    assert config.REDIS_URL == "redis://test-redis:6379/1"


# ──── 2. SCHEMA & VALIDATION TESTS ────
def test_fare_record_validation_success():
    raw = {
        "origin": "BOS",
        "destination": "MDW",
        "departureDate": "2026-06-15",
        "fareType": "WGA",
        "price": 149.0,
        "taxes": 12.5,
        "currency": "USD",
        "cabin": "Economy",
        "seatsRemaining": 5,
        "availability": True,
        "raw_response_hash": "mock_hash_12345",
        "source": "api"
    }
    record = FareRecord.model_validate(raw)
    assert record.origin == "BOS"
    assert record.destination == "MDW"
    assert record.price == 149.0
    assert record.availability is True


def test_fare_record_validation_failure():
    # Invalid IATA code length
    raw_invalid_airport = {
        "origin": "BOSTON",
        "destination": "MDW",
        "departureDate": "2026-06-15",
        "fareType": "WGA",
        "price": 149.0,
        "taxes": 12.5,
        "raw_response_hash": "hash",
        "source": "api"
    }
    with pytest.raises(ValueError):
        FareRecord.model_validate(raw_invalid_airport)

    # Return date prior to departure date
    raw_invalid_dates = {
        "origin": "BOS",
        "destination": "MDW",
        "departureDate": "2026-06-15",
        "returnDate": "2026-06-10",
        "fareType": "WGA",
        "price": 149.0,
        "taxes": 12.5,
        "raw_response_hash": "hash",
        "source": "api"
    }
    with pytest.raises(ValueError):
        FareRecord.model_validate(raw_invalid_dates)


# ──── 3. DOM PARSING TESTS ────
def test_html_parser_extraction():
    mock_html = """
    <html>
        <body>
            <li class="air-booking-select-detail">
                <div class="flight-numbers--flight-number">
                    <span class="actionable--text"># 1024</span>
                </div>
                <div data-test="select-detail--origination-time">
                    <span class="time--value">08:00 AM</span>
                </div>
                <div data-test="select-detail--destination-time">
                    <span class="time--value">10:30 AM</span>
                </div>
                <div class="select-detail--flight-duration">2h 30m</div>
                <div class="flight-stops-badge">Nonstop</div>
                <div class="select-detail--fare">
                    <button class="fare-button--button" aria-label="Wanna Get Away fare $149.00 4 seats remaining">
                        <span class="seats-left-indicator-text">4 left</span>
                    </button>
                </div>
            </li>
            <div class="select-detail--lowest-fare-badge">Save 20% off fall travel!</div>
        </body>
    </html>
    """
    parser = HTMLFareParser()
    flights = parser.parse_flights(mock_html, "BOS", "MDW", "2026-06-15")

    assert len(flights) == 1
    fl = flights[0]
    assert fl["flight_num"] == "1024"
    assert fl["departure"] == "08:00 AM"
    assert fl["arrival"] == "10:30 AM"
    assert fl["duration"] == "2h 30m"
    assert fl["stops"] == "Nonstop"
    assert "Save 20% off fall travel!" in fl["promos"]
    
    assert len(fl["fares"]) == 1
    fare = fl["fares"][0]
    assert fare["fareType"] == "WGA"
    assert fare["price"] == 149.0
    assert fare["seatsRemaining"] == 4
    assert fare["availability"] is True


# ──── 4. RECONCILIATION & DATA QUALITY TESTS ────
def test_api_html_reconciliation():
    api_records = [
        {
            "origin": "BOS",
            "destination": "MDW",
            "departureDate": "2026-06-15",
            "fareType": "WGA",
            "price": 149.0,
            "taxes": 12.5,
            "currency": "USD",
            "cabin": "Economy",
            "seatsRemaining": 9,
            "availability": True,
            "raw_response_hash": "hash_a",
            "source": "api",
            "flight_num": "100",
            "departure": "08:00 AM"
        }
    ]
    
    html_records = [
        {
            "origin": "BOS",
            "destination": "MDW",
            "departureDate": "2026-06-15",
            "flight_num": "100",
            "departure": "08:00 AM",
            "fares": [
                {
                    "fareType": "WGA",
                    "price": 149.0,
                    "seatsRemaining": 2,  # html contains newer lower inventory count
                    "availability": True
                }
            ]
        }
    ]

    reconciled = reconcile_html_with_api(api_records, html_records)
    assert len(reconciled) == 1
    rec = reconciled[0]
    assert rec["source"] == "reconciled"
    assert rec["seatsRemaining"] == 2  # took HTML's lower seats count


def test_validator_pricing_rules():
    engine = DataValidationEngine()
    
    # Valid record
    valid_rec = {
        "origin": "BOS",
        "destination": "MDW",
        "departureDate": "2026-06-15",
        "fareType": "WGA",
        "price": 120.0,
        "taxes": 15.0,
        "currency": "USD",
        "cabin": "Economy",
        "seatsRemaining": 5,
        "availability": True,
        "raw_response_hash": "hash",
        "source": "api"
    }
    
    issues = engine.validate_pricing_logic(valid_rec)
    assert len(issues) == 0

    # Invalid record (tax exceeds price)
    invalid_rec = valid_rec.copy()
    invalid_rec["price"] = 10.0
    invalid_rec["taxes"] = 25.0
    issues = engine.validate_pricing_logic(invalid_rec)
    assert "Tax amount exceeds base fare price" in issues


# ──── 5. ASYNC CLIENT RETRY TESTS ────
@pytest.mark.asyncio
async def test_client_retry_timeout():
    mock_response = MagicMock()
    mock_response.status_code = 200
    
    client = ResilientAPIClient()
    # Mock HTTPX client request logic to raise Timeout, then succeed
    with patch.object(client.client, "request", new_callable=AsyncMock) as mock_request:
        import httpx
        mock_request.side_effect = [
            httpx.TimeoutException("Timeout occurred"),
            httpx.Response(200, text='{"flights": []}', request=httpx.Request("GET", "http://mock-url"))
        ]
        
        # Override retry wait delay for fast test execution
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            res_text, res_hash = await client.get_fares("http://mock-url")
            assert json.loads(res_text) == {"flights": []}
            assert mock_request.call_count == 2
            assert mock_sleep.call_count == 1
