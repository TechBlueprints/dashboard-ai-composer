"""
Canvas LMS Education Provider.

Provides assignments, grades, and calendar from Canvas LMS.
"""

import json
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Tuple

from ..failures import say
from ..interfaces import EducationProvider


class CanvasProvider(EducationProvider):
    """Canvas LMS provider.
    
    Provides access to courses, assignments, grades, and calendar events.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Courses, grades and assignments as the school's system gives them."
        ),
    }
    
    def __init__(self, domain: Optional[str] = None, token: Optional[str] = None,
                 hidden_courses: Optional[List[str]] = None,
                 overdue_days_max: Optional[int] = None):
        """Initialize Canvas provider.

        Args:
            domain: Canvas domain (e.g., school.instructure.com)
            token: Canvas API access token
            hidden_courses: List of course name patterns to hide
            overdue_days_max: Hide missing assignments due more than this many
                days ago (Canvas returns them back to elementary school);
                None/0 = no limit
        """
        self.domain = domain
        self.token = token
        self.hidden_courses = hidden_courses or []
        try:
            self.overdue_days_max = int(overdue_days_max) if overdue_days_max else None
        except (TypeError, ValueError):
            self.overdue_days_max = None
        self._courses_cache: Dict[int, str] = {}
        self._courses_read_at = 0.0
        self._refused: Dict[str, int] = {}   # path -> the code it was last refused with
        self._this_read = threading.local()  # feeds read at the same time, each its own
    
    @property
    def name(self) -> str:
        return "canvas"
    
    def _fetch_json(self, path: str, timeout: int = 10) -> Optional[Dict]:
        """Fetch JSON from Canvas API."""
        return self._fetch(f"https://{self.domain}/api/v1{path}", timeout)[0]

    def _fetch_all(self, path: str, pages: int = 10) -> List[Dict]:
        """A list to its end: Canvas gives a hundred entries at most, and says where the next are."""
        entries, url = [], f"https://{self.domain}/api/v1{path}"
        while url and pages > 0:
            answer, url = self._fetch(url)
            entries += answer or []
            pages -= 1
        return entries

    def _fetch(self, url: str, timeout: int = 10) -> Tuple[Optional[Dict], Optional[str]]:
        """What Canvas answers, or None, and the address of the list's next page if it has one."""
        if not self.domain or not self.token:
            return None, None

        path = url.split("?")[0]
        try:
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {self.token}"
            })

            with urllib.request.urlopen(req, timeout=timeout) as resp:
                answer = json.loads(resp.read().decode())
                further = re.search(r'<([^>]+)>;\s*rel="next"', resp.headers.get("Link") or "")
            self._refused.pop(path, None)
            following = further.group(1) if further else ""
            # The token goes with it: only to the school's own address
            return answer, following if following.startswith(f"https://{self.domain}/") else None
        except urllib.error.HTTPError as e:
            # Log once per distinct code, not every poll: a 401 here means the
            # access token expired and otherwise looks identical to "no data".
            if self._refused.get(path) != e.code:
                self._refused[path] = e.code
                print(f"[Canvas] API {e.code} {e.reason} from {path} "
                      f"(401 = access token expired/revoked)")
            # Refused is an answer. Too much at once (Canvas says that with a 403) and
            # a fault on their side are not
            if e.code == 429 or e.code >= 500 or (e.code == 403 and b"Rate Limit" in e.read(2000)):
                self._this_read.failed = True
            return None, None
        except Exception as e:
            say("canvas", e, "what was read before stays")
            self._this_read.failed = True
            return None, None
    
    def _is_hidden_course(self, course_name: str) -> bool:
        """Check if course should be hidden."""
        course_lower = (course_name or "").lower()
        return any(hidden.lower() in course_lower for hidden in self.hidden_courses)
    
    def _get_courses(self) -> Dict[int, str]:
        """Course ID to name, read again every hour: a new term has other courses.
        When Canvas does not answer, the names stay and the next call asks again."""
        if not self._courses_cache or time.monotonic() - self._courses_read_at > 3600:
            data = self._fetch_json("/courses?enrollment_state=active&per_page=50")
            if data:
                self._courses_cache = {
                    course.get("id"): course.get("name", "Unknown Course") for course in data}
                self._courses_read_at = time.monotonic()
        return self._courses_cache
    
    def get_courses(self) -> List[Dict]:
        """Get list of active courses."""
        courses = []
        data = self._fetch_json("/courses?enrollment_state=active&per_page=50")
        if data:
            for course in data:
                name = course.get("name", "Unknown Course")
                if not self._is_hidden_course(name):
                    courses.append({
                        "id": course.get("id"),
                        "name": name,
                        "code": course.get("course_code"),
                    })
        return courses
    
    def get_assignments(self, course_id: Optional[str] = None) -> List[Dict]:
        """Get upcoming assignments from planner."""
        courses = self._get_courses()
        assignments = []
        
        today = datetime.now().strftime("%Y-%m-%d")
        four_weeks = (datetime.now() + timedelta(days=28)).strftime("%Y-%m-%d")
        
        data = self._fetch_json(
            f"/planner/items?start_date={today}&end_date={four_weeks}&per_page=100"
        )
        
        if data:
            for item in data:
                if item.get("plannable_type") == "calendar_event":
                    continue
                
                course_name = courses.get(item.get("course_id"), "Unknown Course")
                if self._is_hidden_course(course_name):
                    continue
                
                if course_id and str(item.get("course_id")) != str(course_id):
                    continue
                
                plannable = item.get("plannable") or {}
                submissions = item.get("submissions") or {}
                
                assignments.append({
                    "id": plannable.get("id"),
                    "name": plannable.get("title"),
                    "due_at": plannable.get("due_at"),
                    "course_id": item.get("course_id"),
                    "course_name": course_name,
                    "points_possible": plannable.get("points_possible"),
                    "submitted": submissions.get("submitted", False) if isinstance(submissions, dict) else False,
                    "graded": submissions.get("graded", False) if isinstance(submissions, dict) else False,
                    "html_url": item.get("html_url"),
                })
        
        return assignments
    
    def get_missing_assignments(self) -> List[Dict]:
        """Get overdue/missing assignments."""
        courses = self._get_courses()
        missing = []
        
        # The oldest come first, and overdue_days_max drops those: to the end
        data = self._fetch_all("/users/self/missing_submissions?per_page=100")

        if data:
            cutoff = None
            if self.overdue_days_max:
                cutoff = datetime.now().astimezone() - timedelta(days=self.overdue_days_max)
            for item in data:
                course_name = courses.get(item.get("course_id"), "Unknown Course")
                if self._is_hidden_course(course_name):
                    continue
                if cutoff and item.get("due_at"):
                    try:
                        due = datetime.fromisoformat(item["due_at"].replace("Z", "+00:00"))
                        if due < cutoff:
                            continue
                    except ValueError:
                        pass

                missing.append({
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "due_at": item.get("due_at"),
                    "course_id": item.get("course_id"),
                    "course_name": course_name,
                    "points_possible": item.get("points_possible"),
                    "html_url": item.get("html_url"),
                })
        
        return missing
    
    def get_grades(self) -> List[Dict]:
        """Get current grades for all courses."""
        courses = self._get_courses()
        grades = []
        
        data = self._fetch_json("/users/self/enrollments?include[]=total_scores&per_page=50")
        
        if data:
            seen_courses = set()
            for enrollment in data:
                course_id = enrollment.get("course_id")
                if course_id in seen_courses:
                    continue
                seen_courses.add(course_id)
                
                course_name = courses.get(course_id, f"Course {course_id}")
                if self._is_hidden_course(course_name):
                    continue
                
                grade_info = enrollment.get("grades") or {}
                grades.append({
                    "course_id": course_id,
                    "course_name": course_name,
                    "current_score": grade_info.get("current_score"),
                    "current_grade": grade_info.get("current_grade"),
                })
        
        return grades
    
    def get_user_info(self) -> Optional[Dict]:
        """Get current user info."""
        data = self._fetch_json("/users/self")
        if data:
            return {
                "id": data.get("id"),
                "name": data.get("name"),
                "short_name": data.get("short_name"),
            }
        return None
    
    def get_calendar(self, days_ahead: int = 14) -> List[Dict]:
        """Get upcoming calendar events."""
        # Use planner items as calendar events
        return self.get_assignments()
    
    def get_messages(self, limit: int = 10) -> List[Dict]:
        """Get inbox messages/conversations."""
        messages = []
        
        data = self._fetch_json(f"/conversations?scope=inbox&per_page={limit}")
        
        if data:
            for conv in data:
                messages.append({
                    "id": conv.get("id"),
                    "subject": conv.get("subject"),
                    "last_message": conv.get("last_message"),
                    "last_message_at": conv.get("last_message_at"),
                    "message_count": conv.get("message_count"),
                    "participants": conv.get("participants"),
                    "workflow_state": conv.get("workflow_state"),
                })
        
        return messages
    
    def get_recently_graded(self, limit: int = 20) -> List[Dict]:
        """Get recently graded assignments from activity stream."""
        courses = self._get_courses()
        graded = []
        
        data = self._fetch_json(f"/users/self/activity_stream?per_page={limit}")
        
        if data:
            for item in data:
                if item.get("type") != "Submission" or item.get("grade") is None:
                    continue
                
                course_name = courses.get(item.get("course_id"), "Unknown Course")
                if self._is_hidden_course(course_name):
                    continue
                
                # Get points_possible from embedded assignment object
                assignment_obj = item.get("assignment") or {}
                
                graded.append({
                    "id": item.get("id"),
                    "name": item.get("title"),
                    "grade": item.get("grade"),
                    "score": item.get("score"),
                    "points_possible": assignment_obj.get("points_possible"),
                    "graded_at": item.get("created_at"),
                    "course_id": item.get("course_id"),
                    "course_name": course_name,
                    "html_url": item.get("html_url"),
                })
        
        return graded
    
    def get_assignment_details(self, course_id, assignment_id) -> Optional[Dict]:
        """Get detailed info about a specific assignment.
        
        Useful for getting submission_types, is_quiz_assignment, allowed_attempts, etc.
        """
        data = self._fetch_json(f"/courses/{course_id}/assignments/{assignment_id}", timeout=5)
        if data:
            return {
                "id": data.get("id"),
                "name": data.get("name"),
                "is_quiz_assignment": data.get("is_quiz_assignment", False),
                "submission_types": data.get("submission_types", []),
                "allowed_attempts": data.get("allowed_attempts", -1),
                "points_possible": data.get("points_possible"),
                "due_at": data.get("due_at"),
            }
        return None
    
    def get_dashboard_data(self) -> Dict:
        """Get all data needed for dashboard display.

        "unanswered" names the parts Canvas gave no answer for (a timeout, a
        fault on its side): an empty list there does not say there is nothing.
        """
        data = {"user": None, "overdue": [], "upcoming": [], "graded": [], "messages": [],
                "grades": [], "hidden_courses": self.hidden_courses, "unanswered": []}
        for part, read in (("user", self.get_user_info),
                           ("overdue", self.get_missing_assignments),
                           ("upcoming", self.get_assignments),
                           ("graded", self.get_recently_graded),
                           ("messages", self.get_messages),
                           ("grades", self.get_grades)):
            self._this_read.failed = False
            data[part] = read()
            if self._this_read.failed:
                data["unanswered"].append(part)
            if not data["user"]:
                break   # signed out, or not reached: the others would fare no better
        return data
