from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class MediaMatch:
    id: str
    filename: str
    title: str
    caption: str
    kind: str = "photo"


class PhotoRecognitionService(Protocol):
    """Future ArcFace adapter accepts multiple references and returns whole media IDs.

    A match represents ANY matching face in the original, never a final face crop.
    This contract intentionally does not infer participant identity or expose vectors.
    """

    def find_matches(self, references: Sequence[bytes]) -> list[MediaMatch]: ...


DEMO_MEDIA = [
    MediaMatch("coast", "01-the-coast.svg", "The long way round", "Day 01 · Coastal road"),
    MediaMatch(
        "mountains", "02-mountain-morning.svg", "Above the clouds", "Day 02 · Mountain morning"
    ),
    MediaMatch("sunset", "03-last-light.svg", "Just one more sunset", "Day 03 · By the water"),
]


class MockPhotoRecognitionService:
    """Deterministic fixtures. Does not inspect faces or claim real matches."""

    def find_matches(self, references: Sequence[bytes]) -> list[MediaMatch]:
        if not references:
            return []
        return list(DEMO_MEDIA)


def recognition_service() -> PhotoRecognitionService:
    return MockPhotoRecognitionService()


def demo_original(media_id: str) -> bytes:
    # Locally generated illustrations: no external requests, actual people, or private media.
    colors = {
        "coast": ("#9dc3b8", "#345d57", "#e9d7b7"),
        "mountains": ("#c0cfc9", "#6c8074", "#344d45"),
        "sunset": ("#e5b99c", "#ac6752", "#4f6e6b"),
    }
    sky, middle, foreground = colors[media_id]
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 800">
<rect width="1200" height="800" fill="{sky}"/>
<circle cx="880" cy="230" r="105" fill="#f8ecd2"/>
<path d="M0 490L240 240 540 550 800 340 1200 520V800H0Z" fill="{middle}"/>
<path d="M0 610Q310 430 620 640T1200 590V800H0Z" fill="{foreground}"/>
<text x="54" y="740" font-family="sans-serif" font-size="23" fill="#fff">
TRIP MEMORIES / SYNTHETIC DEMO / {media_id.upper()}</text></svg>'''.encode()
