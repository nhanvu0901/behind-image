from bti.compose.text_guard import has_vietnamese


def test_shared_european_accents_do_not_indicate_vietnamese():
    for value in ["Léal Souvenir", "Van Eyck’s Léal Souvenir: man in red with green hood", "Dürer", "Velázquez", "São Paulo", "Château", "à á â ã è é ê ì í ò ó ô õ ù ú ý ü ö ä ç ñ"]:
        assert not has_vietnamese(value), value


def test_distinctive_vietnamese_marks_are_detected():
    for value in ["Đức Mẹ", "bức tranh", "người vợ", "ả ẻ ỉ ỏ ủ ỷ", "ạ ẹ ị ọ ụ ỵ", "ẽ ĩ ũ ỹ", "ấ ầ ẩ ẫ ậ ế ề ể ễ ệ ố ồ ổ ỗ ộ"]:
        assert has_vietnamese(value), value
    assert has_vietnamese("ngu\u031bo\u031bi")


def test_common_vietnamese_words_with_and_without_diacritics():
    for text in ["Chân dung", "CHAN DUNG", "chú thích", "chu thich", "của ông", "và", "các", "một", "bức tranh", "hình", "vợ", "chồng", "ông", "bà", "này", "đây", "được", "là", "nguoi", "nhung", "duoc", "buc tranh", "trong bức tranh"]:
        assert has_vietnamese(text), text


def test_english_words_and_names_are_not_unaccented_vietnamese():
    for text in ["La Grande Jatte", "Judgement Day", "Trong", "Ba Na Hills", "Ba", "Ong", "Va", "Vo", "Day", "La", "Cac", "Mot", "Nay", "Hinh", "Cua", "A landmark in a garden", "tranh", "buc", "trong"]:
        assert not has_vietnamese(text), text
