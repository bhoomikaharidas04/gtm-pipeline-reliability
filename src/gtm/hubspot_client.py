
import requests

from gtm.retry import PermanentError, TransientError


BASE = "https://api.hubapi.com"


def parse_retry_after(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class HubSpotCRM:
    def __init__(self, token: str):
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        })

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            resp = self.session.request(
                method,
                BASE + path,
                timeout=15,
                **kwargs,
            )
        except (requests.ConnectionError, requests.Timeout) as err:
            raise TransientError(str(err)) from err

        if resp.status_code == 429 or resp.status_code >= 500:
            retry_after = parse_retry_after(
                resp.headers.get("Retry-After")
            )
            raise TransientError(
                f"HTTP {resp.status_code}",
                retry_after=retry_after,
            )

        if resp.status_code >= 400:
            raise PermanentError(
                f"HTTP {resp.status_code}: {resp.text[:200]}"
            )

        if not resp.content:
            return {}

        return resp.json()

    def upsert(self, account: dict) -> str:
        props = {
            "name": account["company_name"],
            "domain": account["domain"],
        }

        # 0 means "unknown": never overwrite a real CRM value with it
        if account["employee_count"] > 0:
            props["numberofemployees"] = str(account["employee_count"])

        search = {
            "filterGroups": [{
                "filters": [{
                    "propertyName": "domain",
                    "operator": "EQ",
                    "value": account["domain"],
                }]
            }],
            "limit": 1,
        }

        found = self._request(
            "POST",
            "/crm/v3/objects/companies/search",
            json=search,
        )

        if found.get("results"):
            company_id = found["results"][0]["id"]

            self._request(
                "PATCH",
                f"/crm/v3/objects/companies/{company_id}",
                json={"properties": props},
            )

            return "updated"

        # Description only on create, so we never erase a rep's notes
        if account.get("brief"):
            props["description"] = account["brief"]

        self._request(
            "POST",
            "/crm/v3/objects/companies",
            json={"properties": props},
        )

        return "created"
