/**
 * Canvas grades — horizontal row of per-course grade cards, color-coded by
 * letter grade (ported from canvas/welcome.html .grades-bar / renderGrades).
 * Feed: canvas (canvas.py get_dashboard_data(): grades[], hidden_courses[]).
 */

import { courseName } from "../lib/courseName";
import { useFeed } from "../lib/useFeed";

interface Grade {
  course_id?: number;
  course_name?: string;
  current_score?: number | null;
  current_grade?: string | null;
}

interface CanvasData {
  grades?: Grade[];
  hidden_courses?: string[];
}

function gradeClass(score: number | null | undefined): {
  letter: string;
  cls: string;
} {
  if (score == null) return { letter: "--", cls: "grade-none" };
  if (score >= 90) return { letter: "A", cls: "grade-a" };
  if (score >= 80) return { letter: "B", cls: "grade-b" };
  if (score >= 70) return { letter: "C", cls: "grade-c" };
  if (score >= 60) return { letter: "D", cls: "grade-d" };
  return { letter: "F", cls: "grade-f" };
}

export function CanvasGradesPane() {
  const canvas = useFeed<CanvasData>("canvas");

  if (!canvas) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for grades…</div>
      </div>
    );
  }

  const hidden = (canvas.hidden_courses ?? []).map((h) => h.toLowerCase());
  const grades = (canvas.grades ?? []).filter((g) => {
    const name = (g.course_name ?? "").toLowerCase();
    return !hidden.some((h) => name.includes(h));
  });

  return (
    <div className="pane canvas-grades-pane">
      <div className="pane-title">📊 Grades</div>
      {grades.length === 0 ? (
        <div className="pane-empty">No grades available</div>
      ) : (
        <div className="cg-cards">
          {grades.map((g, i) => {
            const { letter, cls } = gradeClass(g.current_score);
            const scoreStr =
              g.current_score != null ? `${Math.round(g.current_score)}%` : "--";
            return (
              <div key={g.course_id ?? i} className={`cg-card ${cls}`}>
                <div className="cg-course">
                  {courseName(g.course_name ?? "Unknown")}
                </div>
                <div className="cg-letter">{letter}</div>
                <div className="cg-score">{scoreStr}</div>
              </div>
            );
          })}
        </div>
      )}
      <style>{`
        .cg-cards {
          flex: 1;
          display: flex;
          flex-wrap: nowrap;
          gap: 0.8vh;
          align-items: stretch;
          overflow: hidden;
          min-height: 0;
        }
        .cg-card {
          flex: 1 1 0;
          min-width: 0;
          border-radius: calc(var(--radius) / 2);
          padding: 0.8vh 0.6vh;
          text-align: center;
          display: flex;
          flex-direction: column;
          justify-content: center;
        }
        .cg-card.grade-a { background: rgba(34, 139, 34, 0.4); border: 1px solid rgba(34, 139, 34, 0.6); }
        .cg-card.grade-b { background: rgba(144, 238, 144, 0.3); border: 1px solid rgba(144, 238, 144, 0.5); }
        .cg-card.grade-c { background: rgba(255, 193, 7, 0.3); border: 1px solid rgba(255, 193, 7, 0.5); }
        .cg-card.grade-d { background: rgba(255, 152, 0, 0.3); border: 1px solid rgba(255, 152, 0, 0.5); }
        .cg-card.grade-f { background: rgba(220, 53, 69, 0.3); border: 1px solid rgba(220, 53, 69, 0.5); }
        .cg-card.grade-none { background: rgba(128, 128, 128, 0.2); border: 1px solid rgba(128, 128, 128, 0.3); }
        .cg-course {
          font-size: 1.3vh;
          font-weight: 500;
          color: rgba(255, 255, 255, 0.85);
          line-height: 1.15;
          overflow-wrap: break-word;
          display: -webkit-box;
          -webkit-box-orient: vertical;
          -webkit-line-clamp: 2;
          overflow: hidden;
        }
        .cg-letter {
          font-size: 3vh;
          font-weight: 700;
          line-height: 1.2;
        }
        .grade-a .cg-letter { color: #32cd32; }
        .grade-b .cg-letter { color: #90ee90; }
        .grade-c .cg-letter { color: #ffc107; }
        .grade-d .cg-letter { color: #ff9800; }
        .grade-f .cg-letter { color: #dc3545; }
        .grade-none .cg-letter { color: rgba(128, 128, 128, 0.6); }
        .cg-score {
          font-size: 1.3vh;
          font-weight: 600;
          color: rgba(255, 255, 255, 0.7);
          margin-top: 0.2vh;
        }
      `}</style>
    </div>
  );
}
