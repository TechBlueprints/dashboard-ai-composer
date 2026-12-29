"""The POI description expander must reject LLM refusal boilerplate so it
never renders as a place description on the dashboard."""

from providers.poi.configurable import ConfigurablePOIProvider as C


class TestRefusalDetection:
    def test_real_descriptions_pass(self):
        good = [
            "A charming historic district with well-preserved buildings and "
            "local shops worth a stroll.",
            "Popular trailhead offering sweeping canyon views; moderate 3-mile "
            "loop suitable for families.",
            "Family-friendly splash pad and playground, great for cooling off "
            "on a hot afternoon.",
        ]
        for text in good:
            assert not C._is_refusal(text), text

    def test_provided_context_refusals_caught(self):
        refusals = [
            "Information regarding Airbag Jumps is not available in the "
            "provided context.",
            "I am sorry, but I do not have any information regarding Airbag "
            "Jumps in the provided context.",
            "Based on the provided context, no description is available.",
        ]
        for text in refusals:
            assert C._is_refusal(text), text

    def test_apology_and_ai_disclaimers_caught(self):
        refusals = [
            "I'm sorry, I cannot provide a description for this location.",
            "As an AI language model, I don't have details about this place.",
            "I do not have information about this specific location.",
            "Unable to provide a description without more details.",
        ]
        for text in refusals:
            assert C._is_refusal(text), text

    def test_line_wrapped_refusal_caught(self):
        wrapped = ("I am sorry, but I do not\nhave any information regarding\n"
                   "this place in the provided   context.")
        assert C._is_refusal(wrapped)


class TestMetaTextScrub:
    """Echoed prompt phrasing must never render on the activity tiles."""

    def test_verified_list_parenthetical_stripped(self):
        # Production example (a sports park, 2026-08-08).
        text = ("A premier facility for rowing and regatta-related "
                "activities (included from the verified nearby list).")
        assert C._strip_meta_text(text) == (
            "A premier facility for rowing and regatta-related "
            "activities.")

    def test_search_results_parenthetical_stripped(self):
        text = "A cozy diner loved by locals (found in the search results)."
        assert C._strip_meta_text(text) == "A cozy diner loved by locals."

    def test_benign_parentheticals_survive(self):
        texts = [
            "Guided rafting trips for all ages (life jackets provided).",
            "A historic ranch (established 1886) with wagon rides.",
            "Family fun center (open seasonally) with go-karts and mini golf.",
        ]
        for text in texts:
            assert C._strip_meta_text(text) == text, text

    def test_plain_text_untouched(self):
        text = "Popular trailhead offering sweeping canyon views."
        assert C._strip_meta_text(text) == text
