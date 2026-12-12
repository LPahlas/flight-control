from __future__ import annotations

import os
import uuid
from datetime import date
from urllib.parse import quote

import gradio as gr
import httpx

from flightcontrol import catalog

API_BASE_URL = os.environ.get("AIRLINE_API_BASE_URL", "http://127.0.0.1:8080").rstrip("/")

USER_CSS = """
:root, .gradio-container, .gradio-container.dark, gradio-app {
  color-scheme: light !important;
  --page: #f5f7fa;
  --panel: #ffffff;
  --panel-muted: #eef2f6;
  --ink: #253449;
  --muted: #687789;
  --line: #dce3eb;
  --accent: #3478c6;
  --accent-hover: #245d9d;
  --accent-soft: #e8f1fc;
  --good: #237a55;
  --bad: #bd4545;
  --focus: 0 0 0 3px rgb(52 120 198 / 18%);
  --body-background-fill: var(--page) !important;
  --body-text-color: var(--ink) !important;
  --background-fill-primary: var(--page) !important;
  --background-fill-secondary: var(--panel-muted) !important;
  --background-fill-tertiary: var(--panel) !important;
  --block-background-fill: var(--panel) !important;
  --block-label-background-fill: var(--panel-muted) !important;
  --panel-background-fill: var(--panel) !important;
  --input-background-fill: var(--panel) !important;
  --input-border-color: var(--line) !important;
  --block-border-color: var(--line) !important;
  --button-primary-background-fill: var(--accent) !important;
  --button-primary-background-fill-hover: var(--accent-hover) !important;
  --button-secondary-background-fill: var(--panel) !important;
  --button-secondary-background-fill-hover: var(--accent-soft) !important;
  --color-accent: var(--accent) !important;
}
html, body, #root, gradio-app, .gradio-container,
.gradio-container.dark, .gradio-container [role="tabpanel"] {
  background: var(--page) !important;
  color: var(--ink) !important;
}
.gradio-container {
  max-width: 1120px !important;
  margin: auto;
  color: var(--ink) !important;
  font-family: "IBM Plex Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
}
.gradio-container h1, .gradio-container h2, .gradio-container h3,
.gradio-container .prose, .gradio-container .prose * { color: var(--ink) !important; }
.gradio-container a { color: var(--accent) !important; }
.gradio-container .block, .gradio-container .form, .gradio-container .tabitem,
.gradio-container .container, .gradio-container .panel,
.gradio-container fieldset, .gradio-container [role="tabpanel"],
.gradio-container [data-testid="block-info"],
.gradio-container [data-testid="accordion"] {
  background: var(--panel) !important;
  color: var(--ink) !important;
  border-color: var(--line) !important;
  border-radius: 8px !important;
}
.gradio-container label, .gradio-container label span,
.gradio-container span, .gradio-container .info-text { color: var(--muted) !important; }
.gradio-container .wrap, .gradio-container .wrap-inner,
.gradio-container .secondary-wrap, .gradio-container .input-container,
.gradio-container .component-wrap, .gradio-container .styler,
.gradio-container .form, .gradio-container .block,
.gradio-container .container, .gradio-container .timebox,
.gradio-container .label-content, .gradio-container .icon-wrap,
.gradio-container [role="tabpanel"], .gradio-container fieldset {
  background-color: var(--panel) !important;
  color: var(--ink) !important;
  border-color: var(--line) !important;
}
.gradio-container .styler {
  background-color: var(--page) !important;
  border-radius: 8px !important;
}
.gradio-container .form, .gradio-container .block,
.gradio-container .container, .gradio-container .tabitem,
.gradio-container .trip-search-card, .gradio-container .flight-results-card,
.gradio-container .traveler-details-card {
  border-radius: 8px !important;
}
.gradio-container .trip-search-card,
.gradio-container .flight-results-card,
.gradio-container .traveler-details-card {
  background: var(--panel) !important;
  border: 1px solid var(--line) !important;
  border-radius: 8px !important;
  padding: 20px !important;
  margin: 0 0 18px !important;
  box-shadow: 0 5px 18px rgb(25 42 62 / 6%);
}
.gradio-container input:not([type="checkbox"]):not([type="radio"]),
.gradio-container textarea, .gradio-container select,
.gradio-container [role="combobox"] {
  background: var(--panel) !important;
  color: var(--ink) !important;
  border: 1px solid var(--line) !important;
  border-radius: 8px !important;
}
.gradio-container input:focus-visible, .gradio-container textarea:focus-visible,
.gradio-container select:focus-visible, .gradio-container [role="combobox"]:focus-visible {
  outline: none !important;
  border-color: var(--accent) !important;
  box-shadow: var(--focus) !important;
}
.gradio-container input[type="radio"], .gradio-container input[type="checkbox"] { accent-color: var(--accent) !important; }
.gradio-container [role="radio"] {
  background: var(--panel-muted) !important;
  color: var(--ink) !important;
  border: 1px solid var(--line) !important;
  border-radius: 7px !important;
}
.gradio-container [role="radio"][aria-checked="true"] {
  background: var(--accent-soft) !important;
  border-color: var(--accent) !important;
  color: var(--accent-hover) !important;
  box-shadow: inset 0 0 0 1px var(--accent) !important;
}
.gradio-container [role="tab"] {
  background: transparent !important;
  color: var(--muted) !important;
  border-bottom: 2px solid transparent !important;
}
.gradio-container [role="tab"][aria-selected="true"] {
  background: var(--accent-soft) !important;
  color: var(--accent-hover) !important;
  border-bottom: 2px solid var(--accent) !important;
}
.gradio-container button:not(.primary) {
  background: var(--panel) !important;
  color: var(--accent) !important;
  border: 1px solid var(--line) !important;
  border-radius: 8px !important;
}
.gradio-container button:not(.primary):hover {
  background: var(--accent-soft) !important;
  border-color: var(--accent) !important;
  color: var(--accent-hover) !important;
}
.gradio-container button.primary {
  background: var(--accent) !important;
  border-color: var(--accent) !important;
  color: #ffffff !important;
  border-radius: 8px !important;
}
.gradio-container button.primary:hover { background: var(--accent-hover) !important; border-color: var(--accent-hover) !important; }
.gradio-container button.stop { background: var(--panel) !important; border: 1px solid var(--bad) !important; color: var(--bad) !important; }
.gradio-container button:focus-visible { outline: none !important; box-shadow: var(--focus) !important; }
.gradio-container table { border-color: var(--line) !important; }
/* Higher specificity than Gradio's generated :root.dark, even if theme.css loads last. */
:root.dark:root {
  color-scheme: light !important;
  --neutral-50: #f5f7fa !important;
  --neutral-100: #253449 !important;
  --neutral-200: #253449 !important;
  --neutral-300: #687789 !important;
  --neutral-400: #687789 !important;
  --neutral-500: #687789 !important;
  --neutral-600: #dce3eb !important;
  --neutral-700: #dce3eb !important;
  --neutral-800: #ffffff !important;
  --neutral-900: #eef2f6 !important;
  --neutral-950: #f5f7fa !important;
  --body-background-fill: #f5f7fa !important;
  --body-text-color: #253449 !important;
  --body-text-color-subdued: #687789 !important;
  --background-fill-primary: #f5f7fa !important;
  --background-fill-secondary: #eef2f6 !important;
  --block-background-fill: #ffffff !important;
  --block-label-background-fill: #eef2f6 !important;
  --panel-background-fill: #ffffff !important;
  --input-background-fill: #ffffff !important;
  --input-background-fill-hover: #ffffff !important;
  --input-background-fill-focus: #ffffff !important;
  --input-border-color: #dce3eb !important;
  --input-border-color-focus: #3478c6 !important;
  --border-color-primary: #dce3eb !important;
  --block-border-color: #dce3eb !important;
  --color-accent: #3478c6 !important;
  --color-accent-soft: #e8f1fc !important;
  --button-primary-background-fill: #3478c6 !important;
  --button-primary-background-fill-hover: #245d9d !important;
  --button-primary-text-color: #ffffff !important;
  --button-secondary-background-fill: #ffffff !important;
  --button-secondary-background-fill-hover: #e8f1fc !important;
  --button-secondary-text-color: #3478c6 !important;
  --button-secondary-border-color: #dce3eb !important;
  --button-secondary-border-color-hover: #3478c6 !important;
  --checkbox-background-color: #ffffff !important;
  --checkbox-label-background-fill: #eef2f6 !important;
  --checkbox-label-background-fill-selected: #e8f1fc !important;
  --checkbox-label-text-color: #253449 !important;
  --checkbox-label-text-color-selected: #245d9d !important;
  --table-even-background-fill: #ffffff !important;
  --table-odd-background-fill: #f5f7fa !important;
  --code-background-fill: #eef2f6 !important;
}
:root.dark:root body, :root.dark:root .gradio-container,
:root.dark:root .gradio-container .block,
:root.dark:root .gradio-container .form,
:root.dark:root .gradio-container .tabitem,
:root.dark:root .gradio-container [role="tabpanel"],
:root.dark:root .gradio-container [data-testid="block-info"],
:root.dark:root .gradio-container [data-testid="accordion"] {
  background-color: #f5f7fa !important;
  color: #253449 !important;
}
:root.dark:root .gradio-container .block,
:root.dark:root .gradio-container .form,
:root.dark:root .gradio-container .tabitem,
:root.dark:root .gradio-container [data-testid="block-info"],
:root.dark:root .gradio-container [data-testid="accordion"] {
  background-color: #ffffff !important;
  border-color: #dce3eb !important;
}
footer { display: none !important; }
"""


async def _api_request(
    method: str,
    path: str,
    *,
    params: dict | None = None,
    payload: dict | None = None,
) -> dict:
    try:
        async with httpx.AsyncClient(base_url=API_BASE_URL, timeout=5) as client:
            response = await client.request(method, path, params=params, json=payload)
    except httpx.HTTPError as exc:
        return {"error": f"Airline API request failed: {exc}"}

    try:
        body = response.json()
    except ValueError:
        body = {"error": "invalid_response", "detail": response.text[:1000]}
    if not isinstance(body, dict):
        body = {"error": "invalid_response", "detail": "The service returned an unexpected response."}
    return {"status_code": response.status_code, "body": body}


def _integer(value: int | float | None, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label} must be a whole number from {minimum} to {maximum}")
    number = float(value)
    if not number.is_integer() or not minimum <= number <= maximum:
        raise ValueError(f"{label} must be a whole number from {minimum} to {maximum}")
    return int(number)


def _validate_travel_date(value: str | None) -> str | None:
    if not isinstance(value, str) or not value:
        return "Choose a travel date."
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return "Choose a valid date."
    if parsed.isoformat() != value:
        return "Choose a valid date."
    if parsed.year != catalog.YEAR:
        return f"Flights are currently scheduled for {catalog.YEAR}. Choose a date in that year."
    return None


def _service_error(response: dict, fallback: str) -> str:
    if response.get("error"):
        return "We could not reach the reservation service. Please try again."
    status_code = response.get("status_code", 500)
    if status_code >= 500:
        return "The reservation service is temporarily unavailable. Please try again."
    body = response.get("body")
    if isinstance(body, dict):
        detail = body.get("detail")
        if detail:
            return str(detail)
        error = body.get("error")
        if error:
            return str(error).replace("_", " ")
    return fallback


async def _search(
    origin: str,
    destination: str,
    travel_date: str,
    passengers: int | float,
) -> tuple[str, dict, dict[str, str]]:
    try:
        party_size = _integer(passengers, "Passengers", 1, 9)
    except ValueError as exc:
        return (
            f"Please check your trip details: {exc}",
            gr.update(choices=[], value=None),
            {},
        )
    if origin == destination:
        return "Choose two different airports.", gr.update(choices=[], value=None), {}
    date_error = _validate_travel_date(travel_date)
    if date_error:
        return date_error, gr.update(choices=[], value=None), {}

    response = await _api_request(
        "GET",
        "/search",
        params={
            "origin": origin,
            "destination": destination,
            "date": travel_date,
            "passengers": party_size,
        },
    )
    if response.get("status_code") != 200:
        return (
            _service_error(response, "We could not search for flights."),
            gr.update(choices=[], value=None),
            {},
        )

    itineraries = response["body"].get("itineraries", [])
    if not itineraries:
        return (
            "No flights are available for this trip. Try another date or route.",
            gr.update(choices=[], value=None),
            {},
        )

    flight_catalog = catalog.get().by_id
    choices: list[str] = []
    itinerary_map: dict[str, str] = {}
    for option_number, item in enumerate(itineraries, start=1):
        legs = [flight_catalog[flight_id] for flight_id in item["flight_ids"]]
        route = " → ".join(
            [catalog.AIRPORT_BY_CODE[legs[0].origin].city]
            + [catalog.AIRPORT_BY_CODE[leg.destination].city for leg in legs]
        )
        stops = "Nonstop" if item["stops"] == 0 else f"{item['stops']} stop"
        departure = legs[0].departure.astimezone(
            catalog.AIRPORT_BY_CODE[legs[0].origin].zone
        ).strftime("%b %d, %I:%M %p %Z")
        arrival = legs[-1].arrival.astimezone(
            catalog.AIRPORT_BY_CODE[legs[-1].destination].zone
        ).strftime("%b %d, %I:%M %p %Z")
        label = (
            f"Option {option_number} · {route} · {stops} · "
            f"Departs {departure} · Arrives {arrival} · "
            f"${item['price_cents'] / 100:.2f} per traveler · "
            f"{item['seats_available']} seats available"
        )
        choices.append(label)
        itinerary_map[label] = item["itinerary_id"]
    return (
        f"Found {len(choices)} flight options.",
        gr.update(choices=choices, value=choices[0], interactive=True),
        itinerary_map,
    )


async def _create_hold(itinerary_id: str, passengers: int | float) -> tuple[str, str]:
    try:
        party_size = _integer(passengers, "Passengers", 1, 9)
    except ValueError as exc:
        return f"Please check your traveler count: {exc}", ""
    if not itinerary_id:
        return "Search for a trip and choose a flight first.", ""

    response = await _api_request(
        "POST",
        "/holds",
        payload={"itinerary_id": itinerary_id, "passengers": party_size},
    )
    body = response.get("body", {})
    if response.get("status_code") != 201:
        error = body.get("error")
        message = _service_error(response, "Those seats could not be held.")
        if error == "sold_out":
            message = "That option just sold out. Please search again."
        return str(message), ""

    hold_id = body["hold_id"]
    return (
        f"Seats held successfully for 60 seconds. "
        f"Total: ${body['total_cents'] / 100:.2f}. "
        f"Continue to passenger details now.",
        hold_id,
    )


async def _hold_selected(
    label: str,
    itinerary_map: dict[str, str],
    passengers: int | float,
) -> tuple[str, str]:
    return await _create_hold(itinerary_map.get(label or "", ""), passengers)


async def _create_booking(
    passenger_names: str,
    payment_choice: str,
    hold_id: str,
) -> tuple[str, str]:
    if not hold_id:
        return "Hold seats before completing the booking.", ""

    names = [
        {"name": line.strip()}
        for line in passenger_names.splitlines()
        if line.strip()
    ]
    if not names:
        return "Enter at least one passenger name.", ""

    response = await _api_request(
        "POST",
        "/bookings",
        payload={
            "hold_id": hold_id,
            "passengers": names,
            "payment_token": (
                "tok_ok_demo" if payment_choice == "success" else "tok_decline_demo"
            ),
            "idempotency_key": uuid.uuid4().hex,
        },
    )
    body = response.get("body", {})
    if response.get("status_code") not in (200, 201):
        error = body.get("error")
        message = _service_error(response, "The booking could not be completed.")
        if error == "payment_declined":
            message = "The demo payment was declined. Try the successful demo payment."
        elif error == "hold_expired":
            message = "The seat hold has expired. Search and hold the seats again."
        elif error == "passenger_mismatch":
            message = "Enter one passenger name for each seat you held."
        return str(message), ""

    booking_id = body["booking_id"]
    return (
        f"Booking confirmed for {len(names)} traveler{'s' if len(names) != 1 else ''}. "
        f"Total: ${body['total_cents'] / 100:.2f}. "
        f"Keep your booking reference: {booking_id}",
        booking_id,
    )


async def _get_booking(booking_id: str) -> str:
    if not booking_id.strip():
        return "Enter your booking reference."
    response = await _api_request("GET", f"/bookings/{quote(booking_id.strip(), safe='')}")
    if response.get("status_code") != 200:
        if response.get("status_code") == 404:
            return "We could not find that booking reference."
        return _service_error(response, "We could not look up that booking.")
    body = response["body"]
    names = ", ".join(passenger["name"] for passenger in body["passengers"])
    status = "Confirmed" if body["status"] == "confirmed" else "Cancelled"
    return (
        f"**{status} booking**\n\n"
        f"- Reference: `{body['booking_id']}`\n"
        f"- Travelers: {names}\n"
        f"- Flights: {' → '.join(body['flight_ids'])}\n"
        f"- Total: ${body['total_cents'] / 100:.2f}"
    )


async def _cancel_booking(booking_id: str) -> str:
    if not booking_id.strip():
        return "Enter your booking reference."
    response = await _api_request(
        "DELETE", f"/bookings/{quote(booking_id.strip(), safe='')}"
    )
    if response.get("status_code") != 200:
        if response.get("status_code") == 404:
            return "We could not find that booking reference."
        return _service_error(response, "We could not cancel that booking.")
    body = response["body"]
    return (
        f"Booking {body['booking_id']} is cancelled. "
        f"${body['total_cents'] / 100:.2f} would be refunded."
    )


def build_ui() -> gr.Blocks:
    airport_choices = [
        (f"{airport.city} ({airport.code})", airport.code)
        for airport in catalog.AIRPORT_BY_CODE.values()
    ]
    with gr.Blocks(
        title="Northwind Air",
        theme=gr.themes.Soft(primary_hue="blue", neutral_hue="slate").set(
            body_background_fill="#f5f7fa",
            body_background_fill_dark="#f5f7fa",
            body_text_color="#253449",
            body_text_color_dark="#253449",
            body_text_color_subdued="#687789",
            body_text_color_subdued_dark="#687789",
            background_fill_primary="#f5f7fa",
            background_fill_primary_dark="#f5f7fa",
            background_fill_secondary="#eef2f6",
            background_fill_secondary_dark="#eef2f6",
            block_background_fill="#ffffff",
            block_background_fill_dark="#ffffff",
            block_border_color="#dce3eb",
            block_border_color_dark="#dce3eb",
            block_label_background_fill="#eef2f6",
            block_label_background_fill_dark="#eef2f6",
            panel_background_fill="#ffffff",
            panel_background_fill_dark="#ffffff",
            input_background_fill="#ffffff",
            input_background_fill_dark="#ffffff",
            input_background_fill_focus="#ffffff",
            input_background_fill_focus_dark="#ffffff",
            input_background_fill_hover="#ffffff",
            input_background_fill_hover_dark="#ffffff",
            input_border_color="#dce3eb",
            input_border_color_dark="#dce3eb",
            input_border_color_focus="#3478c6",
            input_border_color_focus_dark="#3478c6",
            button_primary_background_fill="#3478c6",
            button_primary_background_fill_dark="#3478c6",
            button_primary_background_fill_hover="#245d9d",
            button_primary_background_fill_hover_dark="#245d9d",
            button_primary_text_color="#ffffff",
            button_primary_text_color_dark="#ffffff",
            button_secondary_background_fill="#ffffff",
            button_secondary_background_fill_dark="#ffffff",
            button_secondary_background_fill_hover="#e8f1fc",
            button_secondary_background_fill_hover_dark="#e8f1fc",
            button_secondary_text_color="#3478c6",
            button_secondary_text_color_dark="#3478c6",
            button_secondary_border_color="#dce3eb",
            button_secondary_border_color_dark="#dce3eb",
            button_secondary_border_color_hover="#3478c6",
            button_secondary_border_color_hover_dark="#3478c6",
            checkbox_background_color="#ffffff",
            checkbox_background_color_dark="#ffffff",
            checkbox_background_color_selected="#3478c6",
            checkbox_background_color_selected_dark="#3478c6",
            checkbox_label_background_fill="#eef2f6",
            checkbox_label_background_fill_dark="#eef2f6",
            checkbox_label_background_fill_selected="#e8f1fc",
            checkbox_label_background_fill_selected_dark="#e8f1fc",
            checkbox_label_text_color="#253449",
            checkbox_label_text_color_dark="#253449",
            checkbox_label_text_color_selected="#245d9d",
            checkbox_label_text_color_selected_dark="#245d9d",
            radio_circle="#3478c6",
            block_radius="8px",
            container_radius="8px",
            input_radius="7px",
            button_small_radius="7px",
            button_medium_radius="7px",
            button_large_radius="8px",
        ),
    ) as demo:
        gr.Markdown(
            "# Northwind Air\n"
            "### Find your next flight"
        )
        hold_id = gr.State("")
        itinerary_map = gr.State({})

        with gr.Tab("Book a trip"):
            with gr.Group(elem_classes=["trip-search-card"]):
                with gr.Row():
                    origin = gr.Dropdown(
                        airport_choices,
                        value="BOI",
                        label="Flying from",
                        interactive=True,
                    )
                    destination = gr.Dropdown(
                        airport_choices,
                        value="JFK",
                        label="Flying to",
                        interactive=True,
                    )
                with gr.Row():
                    travel_date = gr.DateTime(
                        value="2027-05-04",
                        include_time=False,
                        type="string",
                        label="Travel date",
                        info=f"Flights are currently scheduled for {catalog.YEAR}.",
                    )
                    passengers = gr.Number(
                        value=1,
                        precision=0,
                        minimum=1,
                        maximum=9,
                        label="Travelers",
                    )
                search_button = gr.Button("Search flights", variant="primary")

            with gr.Group(elem_classes=["flight-results-card"]):
                search_message = gr.Markdown()
                itinerary = gr.Dropdown(
                    choices=[],
                    label="Available flights",
                    interactive=True,
                )
                hold_button = gr.Button("Hold these seats")
                hold_message = gr.Markdown()

            with gr.Group(elem_classes=["traveler-details-card"]):
                gr.Markdown("#### Traveler and payment details")
                passenger_names = gr.Textbox(
                    label="Traveler names",
                    placeholder="One name per line",
                    lines=3,
                )
                payment = gr.Radio(
                    choices=[
                        ("Use successful demo payment", "success"),
                        ("Test a declined payment", "decline"),
                    ],
                    value="success",
                    label="Payment",
                )
                book_button = gr.Button("Confirm booking", variant="primary")
                booking_message = gr.Markdown()
                booking_reference = gr.Textbox(
                    label="Your booking reference",
                    interactive=False,
                )

            search_button.click(
                _search,
                inputs=[origin, destination, travel_date, passengers],
                outputs=[search_message, itinerary, itinerary_map],
            )
            hold_button.click(
                _hold_selected,
                inputs=[itinerary, itinerary_map, passengers],
                outputs=[hold_message, hold_id],
            )
            book_button.click(
                _create_booking,
                inputs=[passenger_names, payment, hold_id],
                outputs=[booking_message, booking_reference],
            )

        with gr.Tab("My booking"):
            gr.Markdown(
                "Enter the booking reference from your confirmation to look up or "
                "cancel your trip."
            )
            reference_lookup = gr.Textbox(
                label="Booking reference",
                placeholder="For example: b_...",
            )
            lookup_button = gr.Button("View booking")
            lookup_message = gr.Markdown()
            lookup_button.click(
                _get_booking,
                inputs=reference_lookup,
                outputs=lookup_message,
            )

            gr.Markdown("#### Cancel a trip")
            cancel_button = gr.Button("Cancel this booking", variant="stop")
            cancel_message = gr.Markdown()
            cancel_button.click(
                _cancel_booking,
                inputs=reference_lookup,
                outputs=cancel_message,
            )

    return demo
