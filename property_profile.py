"""Asistanın tesis hakkında söyleyebileceği doğrulanmış bilgiler.

Bilgiler koda yazılmaz: tesis/property.json dosyasından okunur (örnek:
tesis/property.example.json). Gerçek dosya repoya girmez. otel-projesi
bağlıysa villanın adı, konumu ve özellikleri siteden eklenir.
"""
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

import config

logger = logging.getLogger("property_profile")

EXAMPLE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tesis", "property.example.json")


@dataclass(frozen=True)
class PropertyProfile:
    name: str = ""
    facts: Dict[str, str] = field(default_factory=dict)
    privacy_url: str = ""

    def merged_with(self, info: Optional[Dict[str, Any]]) -> "PropertyProfile":
        """Site bilgisini ekler; dosyada yazan bilgi önceliklidir."""
        if not info:
            return self
        facts = {}
        if info.get("location"):
            facts["Konum"] = str(info["location"])
        for key, label in (("max_guests", "En fazla misafir"), ("bedrooms", "Yatak odası"),
                           ("bathrooms", "Banyo"), ("min_stay", "En az gece")):
            if info.get(key):
                facts[label] = str(info[key])
        amenities = [str(a["name"]) for a in info.get("amenities") or []
                     if isinstance(a, dict) and a.get("name")]
        if amenities:
            facts["Özellikler"] = ", ".join(amenities[:40])
        return PropertyProfile(
            name=self.name or str(info.get("name") or ""),
            facts={**facts, **self.facts},
            privacy_url=self.privacy_url,
        )


def parse_profile(data: Any) -> PropertyProfile:
    if not isinstance(data, dict):
        raise ValueError("tesis dosyası bir JSON nesnesi olmalı")
    facts = data.get("facts") or {}
    if not isinstance(facts, dict):
        raise ValueError("'facts' bir JSON nesnesi olmalı")
    privacy_url = str(data.get("privacy_url") or "").strip()
    if privacy_url and not privacy_url.startswith("https://"):
        raise ValueError("'privacy_url' https:// ile başlamalı")
    return PropertyProfile(
        name=str(data.get("name") or "").strip(),
        facts={str(k).strip(): str(v).strip() for k, v in facts.items() if str(v).strip()},
        privacy_url=privacy_url,
    )


def load_profile(path: Optional[str] = None) -> PropertyProfile:
    """Dosya yoksa: deneme takviminde örnek tesis, gerçek takvimde boş profil.
    Örnek bilgiler gerçek misafire asla söylenmez."""
    if path is None and config.PROPERTY_PROFILE_JSON:
        return parse_profile(json.loads(config.PROPERTY_PROFILE_JSON))
    path = path or config.PROPERTY_PROFILE_PATH
    if not os.path.isfile(path):
        if config.AVAILABILITY_BACKEND != "mock":
            logger.warning("%s bulunamadı; asistan yalnızca sitedeki bilgileri kullanacak.", path)
            return PropertyProfile()
        path = EXAMPLE_PATH
    with open(path, encoding="utf-8") as f:
        return parse_profile(json.load(f))
