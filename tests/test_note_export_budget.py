from types import SimpleNamespace
from unittest import TestCase

from stateguard.appworld_tools import AppWorldTools, DirectoryNotFound
from stateguard.note_export import ExportGoal, guard_export_dispatch, listed_files, plan_export, repair_export, verify_export
from stateguard.react import ApiBudgetExhausted, CompletionProposal, RunBudget, ToolError
from stateguard.verification_flow import NOTE_EXPORT, VerificationWorkflow


class ExportTools:
    def __init__(self, used_calls: int):
        self.budget = RunBudget(16, 40, app_calls=used_calls)
        self.reads = []

    def dispatch(self, name, arguments):
        self.budget.count_app_call()

    def read(self, app, api, **arguments):
        self.budget.count_app_call()
        self.reads.append(api)
        if api == "show_directory":
            return ["~/backups/Patient_Notes.md"]
        raise ToolError("Unexpected read")

    def unexpected_successful_writes(self):
        return []


class NoteAndFileTools(ExportTools):
    def __init__(self, max_calls: int):
        super().__init__(7)
        self.budget.max_app_calls = max_calls
        self.files = {}

    def dispatch(self, name, call):
        self.budget.count_app_call()
        arguments = call["arguments"]
        self.files[arguments["file_path"]] = arguments["content"]

    def read(self, app, api, **arguments):
        self.budget.count_app_call()
        self.reads.append(api)
        if api == "show_directory":
            if not self.files:
                raise DirectoryNotFound("Directory is absent.")
            return list(self.files)
        if api == "show_note":
            return {"content": f"Note contents for {arguments['note_id']}"}
        if api == "show_file":
            return {"content": self.files[arguments["file_path"]]}
        raise ToolError("Unexpected read")


class TestNoteExportBudget(TestCase):
    def setUp(self):
        self.goal = ExportGoal("~/backups/", {"Patient_Notes.md": 3, "Todo.md": 4}, frozenset())

    def test_executor_leaves_one_request_for_the_file_listing(self):
        tools = ExportTools(38)

        def execute(dispatch, guidance):
            dispatch("call_api", {})
            with self.assertRaises(ApiBudgetExhausted):
                dispatch("call_api", {})
            self.assertEqual(tools.budget.max_app_calls, 39)
            return CompletionProposal(False, "Execution requests exhausted.", "api_budget_exhausted")

        workflow = VerificationWorkflow(NOTE_EXPORT, tools, "", execute)
        workflow.goal = self.goal
        workflow.execute()
        self.assertEqual(tools.budget.max_app_calls, 40)
        workflow.verify()
        self.assertEqual(tools.reads, ["show_directory"])
        self.assertEqual(workflow.verification.reason, "missing_exports")
        self.assertEqual(workflow.verification.evidence["missing_files"], ["Todo.md"])
        self.assertEqual(tools.budget.app_calls, 40)

    def test_budget_exhaustion_during_listing_has_a_specific_reason(self):
        tools = ExportTools(40)
        verification = verify_export(tools, self.goal)
        self.assertEqual(verification.status, "unverifiable")
        self.assertEqual(verification.reason, "export_readback_budget")
        self.assertEqual(verification.evidence["minimum_new_file_calls_from_initial_state"], 4)

    def test_only_the_specific_directory_not_found_response_counts_as_absent(self):
        class Requester:
            message = "Directory with path ~/backups/ is not available in your account."

            def request(self, app, api, **arguments):
                raise RuntimeError('Response status code is 422:\n{"message":"' + self.message + '"}')

        requester = Requester()
        world = SimpleNamespace(
            requester=requester,
            task=SimpleNamespace(
                allowed_apps=["file_system"],
                api_docs={"file_system": {"show_directory": {
                    "method": "GET",
                    "parameters": [
                        {"name": "directory_path", "required": True},
                        {"name": "entry_type", "required": False},
                        {"name": "recursive", "required": False},
                    ],
                }}},
            ),
        )
        tools = AppWorldTools(world, ["file_system"], RunBudget(16, 40))
        self.assertEqual(listed_files(tools, "~/backups/"), (False, frozenset()))
        requester.message = "Access denied."
        with self.assertRaises(ToolError) as error:
            listed_files(tools, "~/backups/")
        self.assertNotIsInstance(error.exception, DirectoryNotFound)

    def test_partial_and_full_export_use_one_source_read_per_verified_file(self):
        for cap, expected_creates, total_calls in ((40, 10, 38), (128, 38, 122)):
            with self.subTest(cap=cap):
                tools = NoteAndFileTools(cap)
                goal = ExportGoal(
                    "~/backups/", {f"Note_{idx:02}.md": idx for idx in range(38)}, frozenset(),
                    initial_listing_app_calls=tools.budget.app_calls,
                )
                plan = plan_export(tools, goal)
                self.assertEqual(plan.evidence["full_verified_export_fits"], cap == 128)
                initial = verify_export(tools, goal)
                self.assertTrue(initial.repairable)
                self.assertTrue(initial.evidence["reused_initial_listing"])
                repair = repair_export(tools, goal, initial)
                final = verify_export(tools, goal)
                self.assertEqual(repair["created_count"], expected_creates)
                self.assertEqual(final.status, "verified" if cap == 128 else "incomplete")
                self.assertEqual(final.evidence["verified_file_count"], expected_creates)
                self.assertEqual(final.evidence["reused_source_digests"], expected_creates)
                self.assertFalse(final.evidence["reused_initial_listing"])
                self.assertEqual(tools.reads.count("show_directory"), 1)
                self.assertEqual(tools.reads.count("show_note"), expected_creates)
                self.assertEqual(tools.reads.count("show_file"), expected_creates)
                self.assertEqual(tools.budget.app_calls, total_calls)

    def test_prepared_export_skips_model_and_verifies_written_files(self):
        tools = NoteAndFileTools(40)
        goal = ExportGoal("~/backups/", {"Todo.md": 4}, frozenset(), initial_listing_app_calls=7)
        workflow = VerificationWorkflow(NOTE_EXPORT, tools, "", lambda *_: self.fail("Unexpected model call"), repair_enabled=True)
        workflow.goal = goal
        workflow.execution_plan = plan_export(tools, goal)
        workflow.execute_plan()
        workflow.verify()
        self.assertEqual(workflow.verification.status, "verified")
        self.assertEqual(workflow.planned_execution["created_count"], 1)
        self.assertEqual(tools.reads.count("show_file"), 1)

    def test_listing_is_read_again_after_an_intervening_api_attempt(self):
        tools = ExportTools(7)
        goal = ExportGoal("~/backups/", {"Todo.md": 4}, frozenset(), initial_listing_app_calls=7)
        tools.budget.count_app_call()
        verification = verify_export(tools, goal)
        self.assertEqual(verification.reason, "unexpected_file_changes")
        self.assertFalse(verification.evidence["reused_initial_listing"])
        self.assertEqual(tools.reads, ["show_directory"])

    def test_digest_only_confirms_an_independently_read_matching_file(self):
        tools = NoteAndFileTools(40)
        goal = ExportGoal("~/backups/", {"Todo.md": 4}, frozenset())
        repair_export(tools, goal, verify_export(tools, goal))
        tools.files["~/backups/Todo.md"] = "Changed after writing"
        verification = verify_export(tools, goal)
        self.assertEqual(verification.reason, "export_content_mismatch")
        self.assertEqual(verification.evidence["mismatched_files"], ["Todo.md"])
        self.assertEqual(verification.evidence["verified_file_count"], 0)

    def test_invalid_app_value_reaches_normal_tool_validation(self):
        def dispatch(name, arguments):
            raise ToolError("Invalid app name.")

        guarded = guard_export_dispatch(SimpleNamespace(dispatch=dispatch), self.goal)
        with self.assertRaisesRegex(ToolError, "Invalid app name"):
            guarded("call_api", {"app": [], "api": "create_file", "arguments": {}})
