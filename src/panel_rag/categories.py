"""Document categories for browsing. Only explicit product words in a filename are inferred."""
import re
from pathlib import Path
from .equipment_names import equipment_words


UNCATEGORIZED = "未分類"
_PRODUCT_WORDS = {
    "電源": r"\bpower supply\b|\bpower supplies\b|電源",
    "センサ": r"\bsensors?\b|センサ",
    "リレー": r"\brelays?\b|リレー",
    "ブレーカ": r"\bbreakers?\b|ブレーカ|遮断器",
    "インバータ": r"\binverters?\b|インバータ",
    "制御盤・筐体": r"\bcabinets?\b|\benclosures?\b|\bcontrol panel\b|制御盤|筐体|キャビネット",
    "端子台": r"\bterminal(?:s| blocks?)?\b|端子台",
    "押しボタン・表示灯": r"\b(?:indicators?|push ?buttons?)\b|表示灯|押しボタン",
    "検査要領": r"\binspection\b|検査要領",
}
CATEGORIES = (*_PRODUCT_WORDS, UNCATEGORIZED)


def filename_category(name: str) -> str:
    stem = equipment_words(Path(name).stem).casefold()
    words = re.sub(r"[-_.]+", " ", stem)
    matches = [category for category, pattern in _PRODUCT_WORDS.items() if re.search(pattern, words)]
    return matches[0] if len(matches) == 1 else UNCATEGORIZED
