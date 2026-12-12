"""Equipment nouns shared by document registration, retrieval and selection."""
import re
import unicodedata


def equipment_words(text: str) -> str:
    """Keep original text at the caller; qualifiers are significant for selection."""
    return re.sub(r"押(?:し)?(?:釦|ボタン)", "押しボタン", unicodedata.normalize("NFKC", text))
