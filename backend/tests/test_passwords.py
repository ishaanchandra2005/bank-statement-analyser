def test_masked_text_keeps_only_the_words_of_statements() -> None:
    from app.services.masking import mask_text

    assert (
        mask_text("UPI/Ravi Kumar/9876543210 Dr 1,250.00")
        == "UPI/aaaa aaaaa/9999999999 Dr 9,999.99"
    )
    assert mask_text("Opening Balance 12.5Cr to Asha") == "Opening Balance 99.9Cr to aaaa"
