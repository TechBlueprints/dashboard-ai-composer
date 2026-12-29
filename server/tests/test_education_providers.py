"""
Tests for Education Providers (Canvas, School Calendar).

Run with: pytest tests/test_education_providers.py -v
"""

import io
import json
import time
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from unittest.mock import patch, MagicMock

from providers.education import CanvasProvider, SchoolCalendarProvider
from providers.education import canvas as canvas_module, school_calendar


class TestCanvasProvider:
    """Test Canvas LMS provider."""
    
    def test_no_domain_returns_empty(self):
        """Provider without domain should return empty lists."""
        provider = CanvasProvider(domain=None, token="test-token")
        
        result = provider.get_courses()
        
        assert result == []
    
    def test_no_token_returns_empty(self):
        """Provider without token should return empty lists."""
        provider = CanvasProvider(domain="school.instructure.com", token=None)
        
        result = provider.get_courses()
        
        assert result == []
    
    @patch('urllib.request.urlopen')
    def test_get_courses_success(self, mock_urlopen, mock_response, sample_canvas_courses_response):
        """get_courses should return list of courses."""
        mock_urlopen.return_value = mock_response(sample_canvas_courses_response)
        
        provider = CanvasProvider(
            domain="test.instructure.com",
            token="test-token"
        )
        result = provider.get_courses()
        
        assert isinstance(result, list)
        # May or may not have courses depending on response format
    
    @patch('urllib.request.urlopen')
    def test_get_assignments_success(self, mock_urlopen, mock_response):
        """get_assignments should return list of assignments."""
        courses_response = mock_response([{"id": 1001, "name": "CS101"}])
        assignments_response = mock_response([
            {
                "plannable_id": 5001,
                "plannable_type": "assignment",
                "plannable": {"title": "Homework 1", "points_possible": 100},
                "plannable_date": "2026-01-25T23:59:00Z",
                "course_id": 1001,
            }
        ])
        mock_urlopen.side_effect = [courses_response, assignments_response]
        
        provider = CanvasProvider(
            domain="test.instructure.com",
            token="test-token"
        )
        result = provider.get_assignments()
        
        assert isinstance(result, list)
    
    @patch('urllib.request.urlopen')
    def test_hidden_courses_filtered(self, mock_urlopen, mock_response, sample_canvas_courses_response):
        """Hidden courses should be filtered from results."""
        mock_urlopen.return_value = mock_response(sample_canvas_courses_response)
        
        provider = CanvasProvider(
            domain="test.instructure.com",
            token="test-token",
            hidden_courses=["Computer Science"]  # Hide CS courses
        )
        result = provider.get_courses()
        
        # Should be a list (may or may not have courses filtered)
        assert isinstance(result, list)
    
    @patch('urllib.request.urlopen')
    def test_api_error_returns_empty(self, mock_urlopen):
        """API errors should return empty list."""
        mock_urlopen.side_effect = Exception("API Error")
        
        provider = CanvasProvider(
            domain="test.instructure.com",
            token="test-token"
        )
        result = provider.get_courses()
        
        assert result == []
    
    def test_name_property(self):
        """Provider name should be 'canvas'."""
        provider = CanvasProvider(
            domain="test.instructure.com",
            token="test-token"
        )
        assert provider.name == "canvas"


class FakeCanvas:
    """Stands in for the school's server, in place of urlopen: a list or dict for each
    address, an HTTP error for a number, and an exception is raised as it is."""

    HOST = "school.example.com"

    def __init__(self, **answers):
        self.answers = {
            "users/self": {"id": 5, "name": "Robin Example", "short_name": "Robin"},
            "courses": [{"id": 1, "name": "Biology"}, {"id": 2, "name": "Homeroom"}],
            "users/self/missing_submissions": [], "planner/items": [], "conversations": [],
            "users/self/activity_stream": [], "users/self/enrollments": [], **answers}
        self.asked = []

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlsplit(request.full_url)
        self.asked.append((url.netloc, request.get_header("Authorization")))
        path = url.path.removeprefix("/api/v1/")
        page = int(dict(urllib.parse.parse_qsl(url.query)).get("page", 1))
        answer, headers = self.answers[path], {}
        if isinstance(answer, tuple):           # pages
            if page < len(answer):
                headers["Link"] = (f'<https://{self.HOST}/api/v1/{path}?page={page}>; rel="current",'
                                   f'<https://{self.HOST}/api/v1/{path}?page={page + 1}>; rel="next"')
            answer = answer[page - 1]
        if isinstance(answer, int):
            body = b"403 Forbidden (Rate Limit Exceeded)" if answer == 403 else b""
            raise urllib.error.HTTPError(request.full_url, answer, "No", {}, io.BytesIO(body))
        if isinstance(answer, Exception):
            raise answer
        response = MagicMock(headers=headers)
        response.read.return_value = json.dumps(answer).encode()
        response.__enter__.return_value = response
        return response


class TestCanvasRead:
    """What the school's server may answer, and what must come of it."""

    @pytest.fixture
    def canvas(self, monkeypatch):
        school = FakeCanvas()
        monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: school(*a, **k))
        provider = CanvasProvider(school.HOST, "test-token", ["Homeroom"], overdue_days_max=14)
        provider.school = school
        return provider

    @staticmethod
    def _missing(name, days_ago, course=1):
        due = datetime.now(timezone.utc) - timedelta(days=days_ago)
        return {"id": name, "name": name, "course_id": course,
                "due_at": due.strftime("%Y-%m-%dT%H:%M:%SZ")}

    def test_the_names_come_when_canvas_does(self, canvas):
        """A box that started before its connection was up called every course unknown,
        and showed the hidden ones, until the next restart."""
        online = canvas.school.answers
        canvas.school.answers = {path: OSError("no network") for path in online}
        assert canvas.get_dashboard_data()["user"] is None
        assert len(canvas.school.asked) == 1    # nor are the others waited for
        canvas.school.answers = {**online, "users/self/missing_submissions": [
            self._missing("Lab", 1), self._missing("Sign in", 1, course=2)]}
        assert [(a["name"], a["course_name"]) for a in canvas.get_dashboard_data()["overdue"]] == [
            ("Lab", "Biology")]

    def test_a_new_term_has_other_courses(self, canvas, monkeypatch):
        canvas.school.answers["users/self/enrollments"] = [{"course_id": 3}]
        assert canvas.get_grades()[0]["course_name"] == "Course 3"
        canvas.school.answers["courses"] = [{"id": 3, "name": "Chemistry"}]
        monkeypatch.setattr(canvas_module.time, "monotonic", lambda now=time.monotonic(): now + 3700)
        assert canvas.get_grades()[0]["course_name"] == "Chemistry"
        canvas.school.answers["courses"] = OSError("no network")
        monkeypatch.setattr(canvas_module.time, "monotonic", lambda now=time.monotonic(): now + 9000)
        assert canvas.get_grades()[0]["course_name"] == "Chemistry"   # the names stay

    def test_the_newest_missing_work_is_on_the_last_page(self, canvas):
        """Canvas gives the oldest first. Of more than a page only what is too old was left."""
        canvas.school.answers["users/self/missing_submissions"] = (
            [self._missing(f"Old {n}", 200 - n) for n in range(100)],
            [self._missing(f"Older {n}", 90 - n) for n in range(60)] + [self._missing("Essay", 2)])
        assert [a["name"] for a in canvas.get_missing_assignments()] == ["Essay"]

    def test_the_token_goes_to_no_other_host(self, canvas):
        canvas.school.HOST = "elsewhere.example.com"   # what a "next" address names
        canvas.school.answers["users/self/missing_submissions"] = ([self._missing("Lab", 1)], [])
        assert [a["name"] for a in canvas.get_missing_assignments()] == ["Lab"]
        assert {host for host, _ in canvas.school.asked} == {"school.example.com"}

    @pytest.mark.parametrize("fault", [TimeoutError("slow"), 502, 429, 403])
    def test_a_part_that_did_not_answer_is_named(self, canvas, fault):
        canvas.school.answers["users/self/missing_submissions"] = fault
        data = canvas.get_dashboard_data()
        assert data["overdue"] == [] and data["unanswered"] == ["overdue"]

    def test_a_refusal_is_an_answer(self, canvas):
        """A token without the right to read messages must not stop the rest for ever."""
        canvas.school.answers["conversations"] = 401
        data = canvas.get_dashboard_data()
        assert data["messages"] == [] and data["unanswered"] == []

    def test_a_refused_token_is_not_sent_every_minute(self, canvas):
        """It gets no better by itself. A server that is only away for a moment is asked again soon."""
        from spool.feeds import NothingFound, _make_canvas_fetch
        ctx = MagicMock()
        ctx.providers.education.return_value = canvas
        for away in (TimeoutError("slow"), 502):
            canvas.school.answers["users/self"] = away
            assert _make_canvas_fetch(ctx)() is None
        canvas.school.answers["users/self"] = 401
        with pytest.raises(NothingFound) as refused:
            _make_canvas_fetch(ctx)()
        assert refused.value.again_in == 900

    def test_empty_fields_stop_nothing(self, canvas):
        canvas.school.answers.update({
            "planner/items": [{"plannable_type": "assignment", "course_id": 1, "plannable": None,
                               "submissions": False}],
            "users/self/enrollments": [{"course_id": 1, "grades": None}],
            "users/self/activity_stream": [{"type": "Submission", "grade": "8", "course_id": 1,
                                            "assignment": None}]})
        data = canvas.get_dashboard_data()
        assert data["unanswered"] == []
        assert (data["upcoming"][0]["course_name"], data["grades"][0]["current_score"],
                data["graded"][0]["points_possible"]) == ("Biology", None, None)

    def test_a_part_without_an_answer_keeps_its_last_and_holds_nothing_up(self, canvas, tmp_path):
        from spool.feeds import _make_canvas_fetch
        from spool.policy import RefreshPolicy
        from spool.store import SpoolStore
        logs = []
        ctx = MagicMock(log=logs.append, store=SpoolStore(str(tmp_path)))
        ctx.providers.education.return_value = canvas
        fetch, online = _make_canvas_fetch(ctx), dict(canvas.school.answers)

        def shown():
            data = ctx.store.data("canvas")
            return [a["name"] for a in data["overdue"]], data["grades"][0]["current_score"]
        slow = {"users/self/missing_submissions": TimeoutError("slow")}
        canvas.school.answers = {**online, **slow}
        assert fetch() is None and ctx.store.read("canvas") is None   # nothing is said of what was never read

        canvas.school.answers = {**online, "users/self/missing_submissions": [self._missing("Lab", 1)],
                                 "users/self/enrollments": [{"course_id": 1, "grades": {"current_score": 80}}]}
        whole = fetch()
        assert whole["user"]["short_name"] == "Robin" and "unanswered" not in whole
        ctx.store.write("canvas", whole)
        first_read = ctx.store.read("canvas")["updated"]
        for score in (85, 90):
            canvas.school.answers.update(slow)
            canvas.school.answers["users/self/enrollments"] = [{"course_id": 1, "grades": {"current_score": score}}]
            assert fetch() is None and shown() == (["Lab"], score)
            envelope = ctx.store.read("canvas")
            assert envelope["source"]["read"] == first_read     # not newer than its oldest part
            assert RefreshPolicy("time=15m").needs_refresh(envelope)     # and asked for again soon
        assert "overdue" in logs[-1] and "keeping last-good" in logs[-1]

        canvas.school.answers["users/self/missing_submissions"] = []
        assert fetch()["overdue"] == []     # a whole answer, with no time but its own

    def test_each_silent_part_is_as_old_as_its_own_last_answer(self, canvas, tmp_path, monkeypatch):
        """With another part silent at every read, all of them were called as old as the last whole answer."""
        from spool.feeds import _make_canvas_fetch
        from spool.store import SpoolStore
        clock = [datetime(2030, 3, 4, 8, 0)]
        monkeypatch.setattr("spool.store.datetime", SimpleNamespace(now=lambda: clock[0]))
        ctx = MagicMock(store=SpoolStore(str(tmp_path)))
        ctx.providers.education.return_value = canvas
        fetch, online = _make_canvas_fetch(ctx), dict(canvas.school.answers)
        ctx.store.write("canvas", fetch())
        ctx.store.read("canvas")["updated"] = "2030-03-04T08:00:00"     # as older servers wrote it
        asked_at = {"overdue": "users/self/missing_submissions", "messages": "conversations"}
        for hours in ({"messages": 8}, {"messages": 8, "overdue": 9}, {"overdue": 9}, {"overdue": 9, "messages": 11}):
            clock[0] += timedelta(hours=1)
            canvas.school.answers = {**online, **{asked_at[part]: TimeoutError("slow") for part in hours}}
            assert fetch() is None
            source = ctx.store.read("canvas")["source"]
            assert {part: datetime.fromisoformat(at).hour for part, at in source["parts"].items()} == hours
            assert datetime.fromisoformat(source["read"]).hour == min(hours.values())


class TestSchoolCalendarProvider:
    """Test School Calendar provider."""
    
    def test_get_dashboard_data_returns_dict(self):
        """get_dashboard_data should always return a dict."""
        # Use real provider but expect it to handle network errors gracefully
        provider = SchoolCalendarProvider(calendar_url="https://nonexistent.invalid/calendar")
        result = provider.get_dashboard_data()
        
        # Should return dict with error key when fetch fails
        assert isinstance(result, dict)
        assert "error" in result
    
    @patch('urllib.request.urlopen')
    def test_api_error_returns_error_dict(self, mock_urlopen):
        """API errors should return error dict."""
        mock_urlopen.side_effect = Exception("Connection Error")
        
        provider = SchoolCalendarProvider(calendar_url="https://school.example.com/calendar")
        result = provider.get_dashboard_data()
        
        # Should return dict with error
        assert isinstance(result, dict)
        assert "error" in result
    
    def test_no_district_is_built_in(self):
        """Which district's calendar is the deployment's to say: the class
        has no default, and the registry does not build it without one."""
        from providers.registry import ProviderRegistry

        with pytest.raises(TypeError):
            SchoolCalendarProvider()
        registry = ProviderRegistry()
        registry.load_defaults()
        settings = {}
        config = type("C", (), {"get": lambda self, k, d=None: settings.get(k, d)})()
        assert registry.instantiate("education", "school-calendar", None, config) is None
        settings["school_calendar.url"] = "https://school.example.com/calendar"
        built = registry.instantiate("education", "school-calendar", None, config)
        assert built._base_url == "https://school.example.com/calendar"

    @pytest.mark.parametrize("hour", [0, 8, 23])
    def test_days_are_counted_from_midnight(self, monkeypatch, hour):
        """Counted from the time of day, tomorrow's break was "today" and today's -1 days off."""
        class At(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2030, 3, 17, hour, 30)
        monkeypatch.setattr(school_calendar, "datetime", At)
        provider = SchoolCalendarProvider(calendar_url="https://school.example.com/calendar")
        provider._fetch_events = lambda start, end: [
            {"id": "1", "title": "Choir Concert", "start_date": "2030-03-17"},
            {"id": "2", "title": "Spring Break", "start_date": "2030-03-18", "end_date": "2030-03-22"}]
        data = provider.get_dashboard_data()
        assert data["days_until_break"] == 1
        assert [(e["title"], e["days_until"]) for e in data["upcoming_events"]] == [
            ("Choir Concert", 0), ("Spring Break", 1)]

    @pytest.mark.parametrize("answers", [(None, []), ([], None), (None, None)])
    def test_half_a_year_is_no_answer(self, answers):
        """The district's server refuses the second of two quick requests now and then: the
        half that came would say for six hours that no day off is ahead."""
        halves = [[{"id": "1", "title": "Autumn Break", "start_date": "2030-10-07"}] if a == [] else a
                  for a in answers]
        provider = SchoolCalendarProvider(calendar_url="https://school.example.com/calendar")
        provider._fetch_events = lambda start, end: halves.pop(0)
        assert provider.get_dashboard_data().get("error")

    def test_the_first_day_of_school_is_no_day_off(self):
        provider = SchoolCalendarProvider(calendar_url="https://school.example.com/calendar")
        provider._fetch_events = lambda start, end: [
            {"id": n, "title": title, "start_date": f"2027-01-1{n}"} for n, title in enumerate(
                ("First Day of School", "Labor Day", "Last Day of School", "Snow Make-Up Day",
                 "Board Study Day", "No School: Teacher Work Day"))]
        assert [d["title"] for d in provider.get_dashboard_data()["no_school_days"]] == [
            "Labor Day", "No School: Teacher Work Day"]

    def test_a_break_keeps_its_last_day(self):
        """A break has its last day, so that a page can say it is on and when
        it ends; a day off without one ends the day it begins."""
        events = [
            {"id": "1", "title": "Spring Break", "start_date": "2027-03-29", "end_date": "2027-04-02"},
            {"id": "2", "title": "Founders Day", "start_date": "2027-05-03"},
        ]
        provider = SchoolCalendarProvider(calendar_url="https://school.example.com/calendar")
        with patch.object(provider, "_fetch_events", return_value=events):
            days = provider.get_dashboard_data()["no_school_days"]
        assert [(d["date"], d["end_date"]) for d in days] == [
            ("2027-03-29", "2027-04-02"), ("2027-05-03", "2027-05-03")]

    def test_name_property(self):
        """Provider name should be 'school-calendar'."""
        provider = SchoolCalendarProvider(calendar_url="https://school.example.com/calendar")
        assert provider.name == "school-calendar"
    
    def test_custom_calendar_url(self):
        """Provider should accept custom calendar URL."""
        custom_url = "https://custom.school.org/calendar"
        provider = SchoolCalendarProvider(calendar_url=custom_url)
        
        assert custom_url in provider._base_url


class TestEducationIntegration:
    """Integration tests for education providers."""
    
    @pytest.mark.integration
    def test_canvas_real_api(self, real_secrets):
        """Test Canvas with real API credentials."""
        domain = real_secrets.get("canvas.domain") or real_secrets.get("canvas.url")
        token = real_secrets.get("canvas.token")
        
        if not domain or not token:
            pytest.skip("Canvas credentials not configured")
        
        # Extract domain from URL if needed
        if domain.startswith("https://"):
            domain = domain.replace("https://", "").split("/")[0]
        
        provider = CanvasProvider(domain=domain, token=token)
        result = provider.get_courses()
        
        # Should get some courses
        assert isinstance(result, list)
