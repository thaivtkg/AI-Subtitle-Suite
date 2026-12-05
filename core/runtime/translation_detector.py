# -*- coding: utf-8 -*-
import re
from typing import Optional, Union

# 1. Ký tự CJK (Nhật Bản Hiragana, Katakana, Kanji, Hàn Quốc Hangul)
CJK_REGEX = re.compile(r"[\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]")

# 2. Ký tự Cyrillic (Tiếng Nga)
CYRILLIC_REGEX = re.compile(r"[\u0400-\u04FF]")

# 3. Ký tự nguyên âm và dấu thanh đặc trưng của Tiếng Việt
VIETNAMESE_DIACRITICS_REGEX = re.compile(
    r"[àáảãạăắằẳẵặâấầẩẫậđèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵ"
    r"ÀÁẢÃẠĂẮẰẲẴẶÂẤẦẨẪẬĐÈÉẺẼẸÊẾỀỂỄỆÌÍỈĨỊÒÓỎÕỌÔỐỒỔỖỘƠỚỜỞỠỢÙÚỦŨỤƯỨỪỬỮỰỲÝỶỸỴ]"
)

# 4. Các từ tiếng Anh phổ biến (dùng để nhận diện câu tiếng Anh không có dấu)
ENGLISH_STOP_WORDS = {
    "the", "be", "to", "of", "and", "a", "in", "that", "have", "i", "it", "for", "not",
    "on", "with", "he", "as", "you", "do", "at", "this", "but", "his", "by", "from",
    "they", "we", "say", "her", "she", "or", "an", "will", "my", "one", "all", "would",
    "there", "their", "what", "so", "up", "out", "if", "about", "who", "get", "which",
    "go", "me", "when", "make", "can", "like", "time", "no", "just", "him", "know",
    "take", "people", "into", "year", "your", "good", "some", "could", "them", "see",
    "other", "than", "then", "now", "look", "only", "come", "its", "over", "think",
    "also", "back", "after", "use", "two", "how", "our", "work", "first", "well",
    "way", "even", "new", "want", "because", "any", "these", "give", "day", "most", "us"
}

CONVERSATIONAL_PARTICLES = {
    "ok", "oke", "okey", "alo", "bye", "ha", "wow", "haha", "hihi", "huhu",
}

# Các từ tiếng Việt thanh ngang thuần túy (không dấu, không trùng từ tiếng Anh thông dụng)
VIETNAMESE_NGANG_WORDS = frozenset({
    "ai", "anh", "bao", "ben", "buon", "cao", "chao", "chay", "chem", "chia",
    "cho", "choi", "chua", "chung", "chuyen", "cua", "cung", "dau", "dem", "di",
    "doi", "dua", "dung", "em", "gan", "ghet", "gia", "giao", "giua", "goi",
    "hai", "han", "het", "hoa", "hoang", "hoi", "hom", "hon", "khai", "khen",
    "khi", "khong", "khoi", "khung", "kia", "kieu", "lai", "lam", "lang", "lau",
    "len", "lieu", "loai", "loi", "luc", "luon", "mai", "mang", "mau", "meo",
    "minh", "moi", "mua", "muoi", "nam", "nang", "nao", "neu", "ngai", "ngang",
    "ngay", "nghe", "nghi", "nghia", "ngoi", "ngon", "ngu", "ngung", "nguoi",
    "nha", "nhanh", "nhau", "nhieu", "nhin", "nho", "nhu", "nhung", "noi", "nua",
    "nuoc", "ong", "phai", "phut", "qua", "quay", "quen", "ra", "rang", "roi",
    "sao", "sau", "sieu", "ta", "tai", "tao", "tay", "thang", "thao", "that",
    "thay", "them", "theo", "thieu", "thit", "thoi", "thu", "thua", "thuong",
    "tien", "toan", "toi", "tra", "trai", "tram", "trang", "trao", "tren", "trong",
    "trua", "truoc", "tuan", "tui", "tung", "tuoi", "vao", "vay", "ve", "viec",
    "vua", "vui", "xa", "xau", "xay", "xem", "xin", "xoay", "xong", "xuong",
    "yeu",
})


def is_vietnamese_translated(text_or_segment: Union[dict, str, None]) -> bool:
    """
    Xác định câu phụ đề đã được dịch sang Tiếng Việt hay chưa.
    Trả về True NẾU VÀ CHỈ NẾU là Tiếng Việt.
    Trả về False nếu là Tiếng Nhật, Tiếng Anh, Tiếng Nga, rỗng hoặc placeholder.
    """
    if isinstance(text_or_segment, dict):
        text = str(text_or_segment.get("text", "")).strip()
    else:
        text = str(text_or_segment or "").strip()

    # Tiêu chí 1: Rỗng hoặc placeholder
    if not text or text == "[ Chưa có nội dung ]":
        return False

    # Tiêu chí 2: Chứa ký tự CJK (Tiếng Nhật, Tiếng Hàn)
    if CJK_REGEX.search(text):
        return False

    # Tiêu chí 2 phụ: Chứa ký tự tiếng Nga
    if CYRILLIC_REGEX.search(text):
        return False

    # Tiêu chí 3: Chứa dấu thanh Tiếng Việt (chắc chắn là Tiếng Việt)
    if VIETNAMESE_DIACRITICS_REGEX.search(text):
        return True

    # Đối chiếu với original_text nếu có: nếu text giống hệt text gốc nhận diện -> chưa dịch
    orig = ""
    if isinstance(text_or_segment, dict):
        orig = str(text_or_segment.get("original_text") or "").strip()
        if orig and orig.lower() == text.lower():
            return False

    # Tiêu chí 4: Xử lý chữ Latinh không dấu (phân biệt Tiếng Anh vs Tiếng Việt không dấu)
    words = set(re.findall(r"\b[a-zA-Z]+\b", text.lower()))
    if words and words.intersection(ENGLISH_STOP_WORDS):
        # Chứa các từ tiếng Anh (ví dụ: "what is this", "lord help my world", "you know")
        return False

    # Nếu bản gốc là CJK/Cyrillic và bản dịch sang chữ Latinh không chứa stop-word tiếng Anh
    if orig and (CJK_REGEX.search(orig) or CYRILLIC_REGEX.search(orig)):
        return True

    # Các câu cảm thán ngắn quốc tế thông dụng được chấp nhận trong sub Việt: ok, alo, bye, wow...
    if words and words.issubset(CONVERSATIONAL_PARTICLES):
        return True

    # Cụm từ tiếng Việt thanh ngang hoàn toàn không có dấu (vd: "Xem ra…", "Sao ta?", "Ai kia?")
    if words and words.issubset(VIETNAMESE_NGANG_WORDS):
        return True

    # Tên riêng Latinh ngắn viết hoa chữ cái đầu (vd: "Dark Lilith.", "Seikou Tenshi Wedding Rose…") giữ nguyên trong sub Việt
    # Hoặc cụm ngắn kết hợp từ tiếng Việt thanh ngang + tên riêng viết hoa (vd: "Xem ra, Lilith!")
    raw_tokens = re.findall(r"[A-Za-z0-9]+", text)
    if 2 <= len(raw_tokens) <= 6:
        if (
            any(tok.lower() in VIETNAMESE_NGANG_WORDS for tok in raw_tokens)
            and all(
                tok.lower() in VIETNAMESE_NGANG_WORDS
                or (tok[0].isupper() and tok.isalpha())
                for tok in raw_tokens
            )
        ):
            return True
        if all(tok[0].isupper() and tok.isalpha() for tok in raw_tokens):
            return True

    # Mặc định: Nếu là câu dài hoàn toàn không có dấu tiếng Việt nào -> Coi là chưa dịch
    return len(words) <= 1


def find_first_untranslated_index(segments: list) -> Optional[int]:
    """
    Tìm chỉ mục 1-based của câu đầu tiên chưa được dịch sang Tiếng Việt.
    Trả về None nếu toàn bộ danh sách đã được dịch.
    """
    if not segments:
        return None
    for i, s in enumerate(segments, 1):
        if not is_vietnamese_translated(s):
            return i
    return None


def find_latest_untranslated_start_index(segments: list) -> Optional[int]:
    """
    Tìm chỉ mục 1-based mở đầu của cụm câu chưa dịch mới nhất (vừa gen/timing ra).
    Quét từ cuối danh sách để luôn bám cụm câu mới nhất thay vì bị kéo về các câu sót ở đầu;
    nếu toàn bộ đã dịch trả về None.
    """
    if not segments:
        return None
    untranslated_mask = [not is_vietnamese_translated(s) for s in segments]
    if not any(untranslated_mask):
        return None
    last_untr = len(segments) - 1
    while last_untr >= 0 and not untranslated_mask[last_untr]:
        last_untr -= 1
    start_untr = last_untr
    while start_untr > 0 and untranslated_mask[start_untr - 1]:
        start_untr -= 1
    return start_untr + 1


def count_translated_segments(segments: list) -> tuple[int, int]:
    """
    Trả về tuple (số câu đã dịch sang Tiếng Việt, tổng số câu).
    """
    if not segments:
        return 0, 0
    translated = sum(1 for s in segments if is_vietnamese_translated(s))
    return translated, len(segments)
