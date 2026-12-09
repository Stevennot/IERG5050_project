import unittest

from stateguard.react import RunBudget, ToolError
from stateguard.rsvp import compare_rsvp, latest_reply, parse_csv, prepare_rsvp, repair_rsvp, verify_rsvp


def message(index, body, outgoing=False, name="Alex Lee", phone="100"):
    owner = {"name": "Owner", "phone_number": "200"}
    guest = {"name": name, "phone_number": phone}
    sender, receiver = (owner, guest) if outgoing else (guest, owner)
    return {
        "text_message_id": index,
        "sent_at": f"2024-05-07T12:{index:02}:00",
        "sender": sender,
        "receiver": receiver,
        "message": body,
    }


class AppFixture:
    def __init__(self):
        self.budget = RunBudget(16, 40)
        self.profile = {"phone_number": "200"}
        self.path = "/home/user/documents/personal/reunion.csv"
        self.content = '\ufeffName,RSVP,Dietary notes\r\nAlex Lee,Yes,"Soup, no nuts"\r\nSam Wu,No,Vegan\r\nJordan Bell,Pending,\r\n'
        self.messages = [
            message(7, "Yes."),
            message(6, "Did you receive the book?", True),
            message(5, "Actually, I won’t be able to attend."),
            message(4, "Yes, I can't bring dessert.", name="Sam Wu", phone="101"),
            message(3, "Can you come to the reunion?", True, name="Sam Wu", phone="101"),
            message(2, "Count me in"),
            message(1, "Can you come to the reunion?", True),
        ]

    def read(self, app, api, **arguments):
        self.budget.count_app_call()
        if api == "show_directory":
            return [self.path]
        if api == "show_file":
            return {"content": self.content}
        if api == "search_text_messages":
            return self.messages
        raise AssertionError(api)

    def dispatch(self, name, call):
        self.budget.count_app_call()
        assert call["app"] == "file_system" and call["api"] == "update_file"
        assert call["arguments"]["file_path"] == self.path
        self.content = call["arguments"]["content"]


class RsvpTests(unittest.TestCase):
    def test_latest_relevant_reply_wins_and_other_data_is_preserved(self):
        tools = AppFixture()
        goal = prepare_rsvp(tools, 'Update the RSVP in "~/documents/personal/".')
        self.assertEqual(goal.reply_ids, (4, 5))
        self.assertEqual(goal.expected[1:], (
            ("Alex Lee", "No", "Soup, no nuts"), ("Sam Wu", "Yes", "Vegan"),
            ("Jordan Bell", "Pending", ""),
        ))
        self.assertTrue(goal.content.startswith("\ufeff"))
        self.assertIn("\r\n", goal.content)
        result = repair_rsvp(tools, goal, compare_rsvp(goal, parse_csv(tools.content)))
        self.assertTrue(result["attempted"])
        self.assertEqual(verify_rsvp(tools, goal).status, "verified")
        self.assertEqual(tools.budget.app_calls, 5)

    def test_reunion_reply_beats_newer_response_to_another_party(self):
        messages = [
            (message(1, "Can you attend the reunion?", True), True),
            (message(2, "I can't wait to come."), False),
            (message(3, "Can you attend the birthday party?", True), True),
            (message(4, "No."), False),
        ]
        self.assertEqual(latest_reply(messages), ("yes", 2))

    def test_table_changes_outside_the_rsvp_column_fail_verification(self):
        tools = AppFixture()
        goal = prepare_rsvp(tools, 'Update the RSVP in "~/documents/personal/".')
        tools.content = goal.content.replace("Vegan", "None")
        self.assertEqual(verify_rsvp(tools, goal).reason, "unexpected_rsvp_changes")

    def test_header_values_and_invited_rows_are_respected(self):
        tools = AppFixture()
        tools.content = "Name,Invited (yes/no),RSVP (unknown/yes/no)\nAlex Lee,yes,unknown\nSam Wu,no,unknown\n"
        tools.messages = [
            message(2, "Yes, I'll be there for the reunion.", name="Sam Wu", phone="101"),
            message(1, "I'll be at the reunion!"),
        ]
        goal = prepare_rsvp(tools, 'Update the RSVP in "~/documents/personal/".')
        self.assertEqual(goal.expected[1:], (("Alex Lee", "yes", "yes"), ("Sam Wu", "no", "unknown")))
        self.assertEqual(goal.reply_ids, (1,))

    def test_duplicate_participant_prevents_preparation(self):
        tools = AppFixture()
        tools.content += "Alex Lee,Pending,\r\n"
        with self.assertRaisesRegex(ToolError, "ambiguous"):
            prepare_rsvp(tools, 'Update the RSVP in "~/documents/personal/".')
