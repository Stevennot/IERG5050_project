from unittest import TestCase

from stateguard.react import RunBudget
from stateguard.todoist_playlist import (
    ADD_TRACK, COMPLETE_TASK, POST_COMMENT, REMOVE_TRACK, PlaylistGoal,
    compare_playlist, repair_playlist, verify_playlist,
)


class PlaylistTools:
    def __init__(self, goal, *, dropped=None, max_calls=40):
        self.goal = goal
        self.tracks = set(goal.initial_tracks)
        self.comments = goal.initial_comments.copy()
        self.completed = False
        self.budget = RunBudget(16, max_calls)
        self.events = []
        self.dropped = dropped

    def read(self, app, api, **_args):
        self.budget.count_app_call()
        self.events.append((app, api))
        if api == "show_playlist":
            return {"owner": {"email": self.goal.owner}, "songs": [{"id": track} for track in self.tracks]}
        if api == "show_task_comments":
            return [
                {"task_comment_id": key, "content": body, "user": {"email": author}}
                for key, (author, body) in self.comments.items()
            ]
        return {"is_completed": self.completed}

    def dispatch(self, name, call):
        self.budget.count_app_call()
        operation = call["app"], call["api"]
        self.events.append(operation)
        if operation == self.dropped:
            return {"message": "OK"}
        args = call["arguments"]
        if operation == ADD_TRACK:
            self.tracks.add(args["song_id"])
        elif operation == REMOVE_TRACK:
            self.tracks.remove(args["song_id"])
        elif operation == POST_COMMENT:
            self.comments[2] = self.goal.owner, args["content"]
        elif operation == COMPLETE_TASK:
            self.completed = True
        return {"message": "OK"}


class TestTodoistPlaylist(TestCase):
    def setUp(self):
        self.goal = PlaylistGoal(
            1, 2, "user@example.test", "Done!", {1: ("friend@example.test", "Suggestions")},
            frozenset({1, 2}), frozenset({3}), frozenset({2}),
        )
        self.initial = compare_playlist(self.goal, self.goal.initial_tracks, self.goal.initial_comments, completed=False)

    def test_todoist_closes_after_playlist_and_comment_readback(self):
        tools = PlaylistTools(self.goal, max_calls=9)
        result = repair_playlist(tools, self.goal, self.initial)
        self.assertTrue(result["attempted"])
        self.assertEqual(tools.events, [
            ADD_TRACK, REMOVE_TRACK, ("spotify", "show_playlist"), POST_COMMENT,
            ("todoist", "show_task_comments"), COMPLETE_TASK,
        ])
        self.assertEqual(verify_playlist(tools, self.goal).status, "verified")
        self.assertEqual(tools.budget.app_calls, 9)

    def test_no_todoist_writes_when_spotify_acknowledges_an_unsaved_edit(self):
        tools = PlaylistTools(self.goal, dropped=ADD_TRACK)
        result = repair_playlist(tools, self.goal, self.initial)
        self.assertEqual(result["reason"], "playlist_not_verified")
        self.assertNotIn(POST_COMMENT, tools.events)
        self.assertNotIn(COMPLETE_TASK, tools.events)

    def test_no_completion_when_todoist_acknowledges_an_unsaved_comment(self):
        tools = PlaylistTools(self.goal, dropped=POST_COMMENT)
        result = repair_playlist(tools, self.goal, self.initial)
        self.assertEqual(result["reason"], "receipt_not_verified")
        self.assertNotIn(COMPLETE_TASK, tools.events)

    def test_budget_for_final_readback_is_reserved_before_writes(self):
        tools = PlaylistTools(self.goal, max_calls=8)
        result = repair_playlist(tools, self.goal, self.initial)
        self.assertEqual(result, {"attempted": False, "reason": "insufficient_budget", "required_api_calls": 9})
        self.assertEqual(tools.events, [])
