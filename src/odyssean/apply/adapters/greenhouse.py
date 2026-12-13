"""Greenhouse adapter (FR-10, FR-11; A34).

Data only: hosts, submit labels, bot-wall indicators and the URL shape of a hosted application
page. The form schema comes from the public `questions=true` API cross-checked against the page
(A26, A29); field rules come from the shared library (A31), which already maps every scalar field
of the fixture pack, so this adapter adds none. The URL shape is a working assumption (A2) until
checked against a real page (A66).
"""

from __future__ import annotations

import re
from typing import ClassVar

from odyssean.apply.adapters.base import COMMON_CAPTCHA_INDICATORS, BaseAdapter
from odyssean.apply.adapters.confirmation import ConfirmationRule
from odyssean.apply.models import AtsName
from odyssean.apply.schema.greenhouse_api import questions_url


class GreenhouseAdapter(BaseAdapter):
    name: ClassVar[AtsName] = "greenhouse"
    hosts: ClassVar[tuple[str, ...]] = ("job-boards.greenhouse.io", "boards.greenhouse.io")
    submit_labels: ClassVar[tuple[str, ...]] = ("Submit Application", "Submit application")
    captcha_indicators: ClassVar[tuple[str, ...]] = COMMON_CAPTCHA_INDICATORS
    fixture_pack: ClassVar[str] = "greenhouse"
    api_schema_supported: ClassVar[bool] = True
    url_path: ClassVar[re.Pattern[str] | None] = re.compile(
        r"/([A-Za-z0-9][A-Za-z0-9_-]{0,99})/jobs/([0-9]{1,18})/?"
    )

    def questions_api_url(self, url: str) -> str | None:
        """The `questions=true` source for an application URL, or None if the URL is not one."""
        ids = self.parse_application_url(url)
        return questions_url(ids[0], ids[1]) if ids else None

    confirmation_rules: ClassVar[tuple[ConfirmationRule, ...]] = (
        ConfirmationRule(
            "greenhouse:confirmation_page",
            re.compile(r"/(?:[\w.-]+/)*(?:confirmation|thanks)/?"),
            ("thank you for applying",),
        ),
    )
