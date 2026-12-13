"""Ashby adapter (FR-10, FR-11; A36).

Data only. Ashby has no public form-schema API we use, so the schema is built from the rendered
page alone (A29). Field rules come from the shared library (A31). The URL shape
`jobs.ashbyhq.com/<org>/<posting id>/application` is a working assumption (A2) until checked (A66).
"""

from __future__ import annotations

import re
from typing import ClassVar

from odyssean.apply.adapters.base import COMMON_CAPTCHA_INDICATORS, BaseAdapter
from odyssean.apply.adapters.confirmation import ConfirmationRule
from odyssean.apply.models import AtsName


class AshbyAdapter(BaseAdapter):
    name: ClassVar[AtsName] = "ashby"
    hosts: ClassVar[tuple[str, ...]] = ("jobs.ashbyhq.com",)
    submit_labels: ClassVar[tuple[str, ...]] = ("Submit Application", "Submit application")
    captcha_indicators: ClassVar[tuple[str, ...]] = COMMON_CAPTCHA_INDICATORS
    fixture_pack: ClassVar[str] = "ashby"
    url_path: ClassVar[re.Pattern[str] | None] = re.compile(
        r"/([A-Za-z0-9][A-Za-z0-9_-]{0,99})"
        r"/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
        r"/application/?"
    )
    confirmation_rules: ClassVar[tuple[ConfirmationRule, ...]] = (
        ConfirmationRule(
            "ashby:confirmation_page",
            re.compile(r"/(?:[\w.-]+/)*(?:confirmation|thanks)/?"),
            ("successfully submitted",),
        ),
    )
