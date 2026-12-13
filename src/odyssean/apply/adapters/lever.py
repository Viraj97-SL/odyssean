"""Lever adapter (FR-10, FR-11; A35).

Data only. Lever has no public form-schema API, so the schema is built from the rendered page
alone (A29). Field rules come from the shared library (A31). The URL shape
`jobs.lever.co/<site>/<posting id>/apply` is a working assumption (A2) until checked (A66).
"""

from __future__ import annotations

import re
from typing import ClassVar

from odyssean.apply.adapters.base import COMMON_CAPTCHA_INDICATORS, BaseAdapter
from odyssean.apply.adapters.confirmation import ConfirmationRule
from odyssean.apply.models import AtsName


class LeverAdapter(BaseAdapter):
    name: ClassVar[AtsName] = "lever"
    hosts: ClassVar[tuple[str, ...]] = ("jobs.lever.co",)
    submit_labels: ClassVar[tuple[str, ...]] = ("Submit application", "Submit Application")
    captcha_indicators: ClassVar[tuple[str, ...]] = COMMON_CAPTCHA_INDICATORS
    fixture_pack: ClassVar[str] = "lever"
    url_path: ClassVar[re.Pattern[str] | None] = re.compile(
        r"/([A-Za-z0-9][A-Za-z0-9_-]{0,99})"
        r"/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/apply/?"
    )
    confirmation_rules: ClassVar[tuple[ConfirmationRule, ...]] = (
        ConfirmationRule(
            "lever:confirmation_page",
            re.compile(r"/(?:[\w.-]+/)*(?:confirmation|thanks)/?"),
            ("application submitted",),
        ),
    )
