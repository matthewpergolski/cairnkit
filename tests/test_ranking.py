"""The word ranking of `memory search`, without the command."""

from cairnkit.ranking import index_words, query_terms, stem


def test_words_drop_filler_and_stem():
    assert index_words("The Retries, and the EMAILS!") == [
        "the",
        "retry",
        "retrie",
        "and",
        "the",
        "email",
        "emails",
    ]
    assert query_terms("How are email retries handled again?") == [
        "email",
        "retries",
        "handled",
    ]
    assert query_terms("movie movies") == ["movie"]
    assert query_terms("the of") == ["the", "of"]
    assert query_terms("?!") == []
    assert stem("processes") == "process" and stem("class") == "class" and stem("is") == "is"


def test_stem_keeps_a_word_and_its_plural_together():
    for single, plural in [("box", "boxes"), ("index", "indexes"), ("retry", "retries")]:
        assert stem(plural) == stem(single)
