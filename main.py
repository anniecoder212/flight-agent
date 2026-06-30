from fastapi import FastAPI, Form
from fastapi.responses import PlainTextResponse
import httpx
import json
import os
from dotenv import load_dotenv
from twilio.twiml.messaging_response import MessagingResponse

load_dotenv()
app = FastAPI()
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY")
sessions = {}

async def search_flights(origin, destination, date, adults=1):
    async with httpx.AsyncClient() as client:
        r = await client.get(
            "https://skyscanner-flights-travel-api.p.rapidapi.com/flights/searchFlights",
            headers={"Content-Type": "application/json", "x-rapidapi-host": "skyscanner-flights-travel-api.p.rapidapi.com", "x-rapidapi-key": RAPIDAPI_KEY},
            params={"originSkyId": origin, "destinationSkyId": destination, "originEntityId": origin, "destinationEntityId": destination, "date": date, "adults": str(adults), "childrens": "0", "infants": "0", "cabinClass": "economy", "currency": "INR", "market": "IN", "countryCode": "IN"},
            timeout=25,
        )
        data = r.json()
        itineraries = data.get("itineraries", [])
        if not itineraries:
            return []
        flights = []
        for item in itineraries[:5]:
            try:
                leg = item["legs"][0]
                price_amount = item["price"]["amount"]
                price_formatted = item["price"].get("formatted", f"INR {price_amount}")
                carrier_name = leg["carriers"][0]["name"] if leg.get("carriers") else "Unknown"
                flights.append({"carrier": carrier_name, "departure": leg["departure"], "arrival": leg["arrival"], "duration_minutes": leg["durationMinutes"], "stops": leg["stopCount"], "price_amount": price_amount, "price_formatted": price_formatted, "booking_url": item.get("bookingUrl", ""), "origin": leg["origin"], "destination": leg["destination"]})
            except:
                continue
        flights.sort(key=lambda x: x["price_amount"])
        return flights

def format_flights(flights):
    if not flights:
        return "No flights found. Try different dates?"
    lines = ["Here are the best options:\n"]
    for i, f in enumerate(flights[:3], 1):
        dep = f["departure"][11:16]
        arr = f["arrival"][11:16]
        mins = f["duration_minutes"]
        duration = f"{mins // 60}h {mins % 60}m"
        stops = "Non-stop" if f["stops"] == 0 else f"{f['stops']} stop"
        lines.append(f"{i}. {f['carrier']}\n   {dep} to {arr} | {duration} | {stops}\n   {f['price_formatted']}")
    lines.append("\nReply 1, 2, or 3 to get booking link")
    lines.append("Or say a new search like Mumbai to Goa tomorrow")
    return "\n".join(lines)

async def parse_flight_intent(user_message, history):
    system = "You are a flight booking assistant for India. Extract flight search details. Always respond ONLY in JSON format with these keys: action (search/select/clarify/greet), origin_iata (3-letter code or null), destination_iata (3-letter code or null), date (YYYY-MM-DD or null), adults (integer), selection (null or 1 or 2 or 3 as integer), clarification_needed (null or string). Indian IATA codes: Delhi=DEL Mumbai=BOM Bangalore=BLR Chennai=MAA Hyderabad=HYD Kolkata=CCU Pune=PNQ Goa=GOI Jaipur=JAI Kochi=COK. Today is 2026-06-29. Tomorrow is 2026-06-30. This Saturday is 2026-07-04. If user says hi/hello set action to greet. If user sends just a number 1, 2, or 3 set action to select and selection to that integer."
    messages = history[-6:] + [{"role": "user", "content": user_message}]
    async with httpx.AsyncClient() as client:
        r = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": "claude-sonnet-4-6", "max_tokens": 300, "system": system, "messages": messages},
            timeout=15,
        )
        text = r.json()["content"][0]["text"]
        text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        return json.loads(text)

def build_twiml(message):
    resp = MessagingResponse()
    resp.message(message)
    return str(resp)

@app.post("/webhook")
async def whatsapp_webhook(Body: str = Form(...), From: str = Form(...)):
    user_msg = Body.strip()
    phone = From
    session = sessions.get(phone, {"history": [], "last_flights": []})
    try:
        intent = await parse_flight_intent(user_msg, session["history"])
    except Exception:
        return PlainTextResponse(build_twiml("Something went wrong. Try: Delhi to Mumbai tomorrow"), media_type="text/xml")
    session["history"].append({"role": "user", "content": user_msg})
    action = intent.get("action")
    reply = ""
    if action == "greet":
        reply = "Welcome to FlightBot!\n\nTell me where you want to fly:\nDelhi to Mumbai tomorrow\nBangalore to Goa this Saturday"
    elif action == "clarify":
        missing = str(intent.get("clarification_needed", ""))
        if "origin" in missing:
            reply = "Where are you flying from?"
        elif "destination" in missing:
            reply = "Where do you want to fly to?"
        elif "date" in missing:
            reply = "What date? e.g. 5 July or this Saturday"
        else:
            reply = "Can you give me: from city, to city, and date?"
    elif action == "search":
        origin = intent.get("origin_iata")
        dest = intent.get("destination_iata")
        date = intent.get("date")
        if not all([origin, dest, date]):
            reply = "I need:\n"
            if not origin:
                reply += "- Where from?\n"
            if not dest:
                reply += "- Where to?\n"
            if not date:
                reply += "- What date?"
        else:
            flights = await search_flights(origin, dest, date, intent.get("adults", 1))
            session["last_flights"] = flights
            reply = format_flights(flights)
    elif action == "select":
        sel = intent.get("selection")
        if isinstance(sel, str) and sel.strip().isdigit():
            sel = int(sel.strip())
        elif not isinstance(sel, int):
            sel = None
        flights = session.get("last_flights", [])
        if sel and flights and 1 <= sel <= len(flights):
            f = flights[sel - 1]
            dep_date = f["departure"][:10]
            dep_time = f["departure"][11:16]
            booking_url = f"https://www.makemytrip.com/flight/search?itinerary={f['origin']}-{f['destination']}-{dep_date}&tripType=O&paxType=A-1_C-0_I-0&intl=false&cabinClass=E"
            reply = f"Great choice!\n\n{f['carrier']}\n{dep_date} at {dep_time}\n{f['price_formatted']}\n\nBook here:\n{booking_url}\n\nSearch another? Just type a new route!"
        else:
            reply = "Please reply 1, 2, or 3 to select a flight."
    else:
        reply = "Tell me where you want to fly!\nExample: Delhi to Mumbai tomorrow"
    session["history"].append({"role": "assistant", "content": reply})
    sessions[phone] = session
    return PlainTextResponse(build_twiml(reply), media_type="text/xml")

@app.get("/")
def health():
    return {"status": "FlightBot is running"}