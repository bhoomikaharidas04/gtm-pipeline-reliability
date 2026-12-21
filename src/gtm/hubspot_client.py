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

        # A 200 that is not JSON (for example an error page from a proxy)
        # must not crash the whole run.
        try:
            return resp.json()
        except ValueError as err:
            raise PermanentError("response was not valid JSON") from err

    def upsert(self, account: dict) -> str:
        """Create the company in HubSpot, or update it if it exists.

        Returns 'created', 'updated', or 'unchanged' (the company exists
        and there was nothing safe to update).

        Rules that protect what people have entered in HubSpot:
        - name and description are only sent when the company is created
        - an unknown employee count (0) is never sent
        """
        employees = None
        if account["employee_count"] > 0:
            employees = str(account["employee_count"])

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

            changes = {}
            if employees:
                changes["numberofemployees"] = employees

            if not changes:
                return "unchanged"

            self._request(
                "PATCH",
                f"/crm/v3/objects/companies/{company_id}",
                json={"properties": changes},
            )

            return "updated"

        props = {
            "name": account["company_name"],
            "domain": account["domain"],
        }

        if employees:
            props["numberofemployees"] = employees

        if account.get("brief"):
            props["description"] = account["brief"]

        self._request(
            "POST",
            "/crm/v3/objects/companies",
            json={"properties": props},
        )

        return "created"