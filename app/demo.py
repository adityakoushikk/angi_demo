"""Optional fictional records for the isolated --demo database."""
import json
from uuid import uuid5, NAMESPACE_URL

from .dashboard import FIXTURE
from .schemas import AngiLead

# First, last, account, category, urgency, request, number of identical webhook retries.
EXAMPLES = [
    ("Mia", "Chen", "123456", "House Cleaning", "Next Week", "A move-out clean for a two-bedroom apartment.", 0),
    ("James", "Wilson", "789012", "Water Heater Repair", "Today", "The hot water runs out after a few minutes.", 0),
    ("Nina", "Patel", "345678", "Furnace Tune-up", "Flexible", "Annual furnace inspection before winter.", 1),
    ("Oliver", "Kim", "123456", "Window Cleaning", "This Week", "Wash the windows on the ground floor.", 0),
    ("Elena", "Cruz", "789012", "Drain Cleaning", "Today", "The kitchen sink drains very slowly.", 0),
    ("Lucas", "Davis", "345678", "AC Repair", "Tomorrow", "The air conditioner is blowing warm air.", 0),
    ("Amelia", "Brooks", "123456", "Deep Cleaning", "This Week", "Clean the kitchen and two bathrooms before guests arrive.", 1),
    ("Marcus", "Reed", "789012", "Faucet Repair", "Tomorrow", "The bathroom faucet has a persistent leak.", 0),
    ("Sofia", "Bennett", "123456", "House Cleaning", "This Week", "I would like a quote for recurring cleaning every two weeks.", 0),
]


def seed_examples(db, mail):
    if mail.mode != "preview":
        raise ValueError("--demo is for preview mode only.")
    fixture = json.loads(FIXTURE.read_text())
    ids = [str(uuid5(NAMESPACE_URL, f"netic-demo/{i}")) for i in range(len(EXAMPLES))]
    if not db.list_leads():
        for i, (first, last, account, service, urgency, note, retries) in enumerate(EXAMPLES):
            address = {"AddressFirstLine": f"{141+i} Maple Ave", "AddressSecondLine": "",
                       "City": "Denver", "State": "CO", "PostalCode": f"8020{i+1}"}
            if account == "345678":
                address.update(City="Albuquerque", State="NM", PostalCode="87122")
            payload = dict(fixture, FirstName=first, LastName=last, PhoneNumber=f"303555010{i}",
                           PostalAddress=address, Email=f"{first}.{last}@example.com".lower(),
                           ALAccountId=account, CorrelationId=ids[i], Category=service,
                           Description=note, Urgency=urgency)
            AngiLead.model_validate(payload)
            for _ in range(1+retries):
                db.ingest(payload, mode="preview", sender=mail.sender)
    return [lead["id"] for lead in db.list_leads() if lead["correlation_id"] in ids]
