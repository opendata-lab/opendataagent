from core.pi_runtime import accumulate_usage, context_tokens


def test_context_tokens_counts_fresh_and_cached_prompt():
    assert context_tokens({"input_tokens": 4733, "output_tokens": 900, "cache_read_input_tokens": 35456}) == 40189
    assert context_tokens({"output_tokens": 10}) is None
    assert context_tokens(None) is None


def test_accumulate_usage_sums_totals_but_keeps_the_latest_context_size():
    first = accumulate_usage(None, {"input_tokens": 100, "output_tokens": 20, "context_tokens": 100})
    second = accumulate_usage(first, {"input_tokens": 300, "output_tokens": 30, "context_tokens": 300})

    assert second["input_tokens"] == 400
    assert second["output_tokens"] == 50
    # The context ring reads how large the last call was, not a running total.
    assert second["context_tokens"] == 300
