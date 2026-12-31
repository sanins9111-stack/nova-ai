from __future__ import annotations

class ProjectAnalyzer:
    def analyze(self, folder):
        return {"path": str(folder), "scan": {"executed_project_code": False}}
