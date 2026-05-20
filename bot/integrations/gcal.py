"""Google Calendar integration via service account."""
import asyncio
from datetime import datetime
from functools import partial

from google.oauth2 import service_account
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar"]


class GCalClient:
    def __init__(self, credentials_file: str, calendar_id: str):
        self.calendar_id = calendar_id
        self._credentials_file = credentials_file
        self._service = None

    def _build_service(self):
        creds = service_account.Credentials.from_service_account_file(
            self._credentials_file, scopes=SCOPES
        )
        return build("calendar", "v3", credentials=creds)

    def _get_service(self):
        if self._service is None:
            self._service = self._build_service()
        return self._service

    async def _run(self, fn, *args, **kwargs):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, partial(fn, *args, **kwargs))

    async def create_event(
        self,
        title: str,
        description: str,
        start: datetime,
        end: datetime,
    ) -> str:
        """Create a calendar event and return its event ID."""
        service = self._get_service()
        body = {
            "summary":     title,
            "description": description,
            "start":       {"dateTime": start.isoformat(), "timeZone": "UTC"},
            "end":         {"dateTime": end.isoformat(),   "timeZone": "UTC"},
        }
        event = await self._run(
            service.events().insert(calendarId=self.calendar_id, body=body).execute
        )
        return event["id"]

    async def delete_event(self, event_id: str) -> None:
        service = self._get_service()
        await self._run(
            service.events().delete(calendarId=self.calendar_id, eventId=event_id).execute
        )

    async def update_event(self, event_id: str, **fields) -> None:
        service = self._get_service()
        event = await self._run(
            service.events().get(calendarId=self.calendar_id, eventId=event_id).execute
        )
        event.update(fields)
        await self._run(
            service.events().update(calendarId=self.calendar_id, eventId=event_id, body=event).execute
        )
