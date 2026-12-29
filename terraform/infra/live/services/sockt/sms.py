#!/usr/bin/env python3
"""Read only US toll-free prerequisites. No registrations, sends or state."""
import json
import os
import re
import sys
from http.client import HTTPException
from urllib.request import build_opener, HTTPRedirectHandler, Request
from uuid import UUID

from ops import require


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url, key):
    request = Request(url, headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
    with build_opener(NoRedirect).open(request, timeout=12) as response:
        require(response.status == 200, "Unexpected API status")
        payload = json.loads(response.read(1024 * 1024))
        return payload.get("data", payload)


def bird(number):
    key = os.environ["BIRD_API_KEY"]
    region = re.match(r"bk_(us1|eu1)_", key)
    require(region, "Use a regional Bird workspace key")
    host = "https://" + region.group(1) + ".platform.bird.com/v1"
    sender_id = os.environ["SOCKT_BIRD_SENDER_ID"]
    require(re.fullmatch("snd_[a-z0-9]+", sender_id), "Invalid Bird sender ID")
    url = host + "/sms/senders/" + sender_id
    sender = get(url, key)
    require(sender["id"] == sender_id and sender["sender"] == number
            and re.fullmatch("nda_[a-z0-9]+", sender["number_id"]), "Wrong Bird sender")
    item = get(host + "/numbers/" + sender["number_id"], key)
    require(item["id"] == sender["number_id"] and item["number"] == number, "Wrong Bird number")
    require(item["ownership"]["satisfied"] is True and item["status"] == "active",
            "Bird number ownership or activation incomplete")
    rows = get(url + "/requirements?country_code=US", key)
    us = [r for r in rows if r["country_code"] == "US" and r["program"] == "tfn"]
    require(len(us) == 1 and us[0]["status"] == "approved"
            and us[0]["destination_enabled"] is True and sender["status"] == "active"
            and "US" in sender["destinations"]["active"], "Bird US toll-free registration or route incomplete")


def telnyx(number):
    request_id = str(UUID(os.environ["SOCKT_TELNYX_REQUEST_ID"]))
    item = get("https://api.telnyx.com/v2/messaging_tollfree/verification/requests/" + request_id,
               os.environ["TELNYX_API_KEY"])
    require(item["id"] == request_id and any(n["phoneNumber"] == number for n in item["phoneNumbers"]),
            "Wrong Telnyx request or number")
    require(item["verificationStatus"] == "Verified", "Telnyx toll-free verification incomplete")


def main():
    require(sys.argv[1:] in (["prod", "bird"], ["prod", "telnyx"]), "Usage: sms.py prod bird|telnyx")
    vendor = sys.argv[2]
    number = os.environ["SOCKT_" + vendor.upper() + "_NUMBER"]
    require(re.fullmatch(r"\+18(00|33|44|55|66|77|88)[0-9]{7}", number), "Expected toll-free E.164 number")
    {"bird": bird, "telnyx": telnyx}[vendor](number)
    print(vendor, "registration checks passed. Delivery remains a separate decision.")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, TypeError, AttributeError, HTTPException, OSError):
        sys.exit("Could not verify carrier. Check credentials, IDs and API access.")
