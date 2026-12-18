import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import httpx

import services.epic_games_service as service


NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _offer(*, percentage=0, start=NOW - timedelta(days=1), end=NOW + timedelta(days=1)):
    return {
        "discountSetting": {"discountPercentage": percentage},
        "startDate": start.isoformat(),
        "endDate": end.isoformat(),
    }


def _element(title="Example Game", **extra):
    element = {
        "title": title,
        "id": "offer-id",
        "namespace": "namespace-id",
        "description": "Description",
        "offerType": "BASE_GAME",
        "promotions": {"promotionalOffers": [{"promotionalOffers": [_offer()]}]},
        "offerMappings": [{"pageSlug": "example-game"}],
    }
    element.update(extra)
    return element


def _payload(elements):
    return {"data": {"Catalog": {"searchStore": {"elements": elements}}}}


def test_parser_includes_only_free_promotions_active_now():
    active = _element()
    future = _element(
        "Future Game",
        promotions={
            "promotionalOffers": [
                {"promotionalOffers": [_offer(start=NOW + timedelta(days=1))]}
            ]
        },
    )
    expired = _element(
        "Expired Game",
        promotions={
            "promotionalOffers": [
                {"promotionalOffers": [_offer(end=NOW - timedelta(seconds=1))]}
            ]
        },
    )
    paid = _element(
        "Paid Game",
        promotions={
            "promotionalOffers": [
                {"promotionalOffers": [_offer(percentage=20)]}
            ]
        },
    )

    games = service.parse_promotions(_payload([active, future, expired, paid]), NOW)

    assert [game.title for game in games] == ["Example Game"]


def test_parser_checks_all_promotion_groups_and_resolves_safe_slug_fallbacks():
    element = _element(
        "Bundle",
        offerType="BUNDLE",
        offerMappings=[{"pageSlug": "bad?slug"}, {"pageSlug": "/valid-bundle/home/"}],
        catalogNs={"mappings": [{"pageSlug": "catalog-slug"}]},
        productSlug="product-slug",
        urlSlug="url-slug",
        promotions={
            "promotionalOffers": [
                {"promotionalOffers": [{"discountSetting": {"discountPercentage": 0}}]},
                {"promotionalOffers": [_offer()]},
            ]
        },
    )

    games = service.parse_promotions(_payload([element]), NOW)

    assert len(games) == 1
    assert games[0].url == "https://store.epicgames.com/en-US/bundles/valid-bundle"


def test_parser_uses_catalog_mapping_then_product_slug_and_rejects_bad_urls():
    catalog_mapped = _element(
        "Catalog mapped",
        offerMappings=[],
        catalogNs={"mappings": [{"pageSlug": "catalog/game"}]},
        productSlug="fallback-game",
    )
    product_slug = _element("Product slug", offerMappings=[], productSlug="product-only")
    invalid = _element(
        "Invalid slug",
        offerMappings=[],
        catalogNs={"mappings": []},
        productSlug="../outside",
        urlSlug="",
    )

    games = service.parse_promotions(_payload([catalog_mapped, product_slug, invalid]), NOW)

    assert [game.url for game in games] == [
        "https://store.epicgames.com/en-US/p/catalog/game",
        "https://store.epicgames.com/en-US/p/product-only",
    ]


def test_parser_handles_malformed_payload_and_elements():
    assert service.parse_promotions(None, NOW) == []
    assert service.parse_promotions({"data": {"Catalog": {}}}, NOW) == []
    assert service.parse_promotions(_payload([None, "invalid", {"promotions": []}]), NOW) == []


def test_parser_does_not_mutate_api_payload():
    data = _payload([_element()])
    original = deepcopy(data)

    service.parse_promotions(data, NOW)

    assert data == original


def test_get_promotions_retries_and_caches_successful_response(monkeypatch, tmp_path):
    calls = []
    data = _payload([_element()])

    class MockAsyncTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(503, request=request)
            return httpx.Response(200, json=data, request=request)

    monkeypatch.setattr(service, "PROMOTIONS_RETRY_DELAY", 0)
    monkeypatch.setattr(service, "RUNTIME_DIR", tmp_path)

    games = asyncio.run(
        service.get_promotions(
            transport=MockAsyncTransport(),
            now=NOW,
        )
    )

    assert [game.title for game in games] == ["Example Game"]
    assert len(calls) == 2
    assert all(request.url.params["locale"] == "en-US" for request in calls)
    assert (tmp_path / "promotions.json").exists()
