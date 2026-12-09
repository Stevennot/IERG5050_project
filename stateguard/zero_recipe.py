"""Zero-recipe experimental workflow. All task-specific conditions come from the model."""
from contextlib import contextmanager
import json

from .react import ApiBudgetExhausted, CompletionProposal, ModelError, ToolError, run_react, tool_spec


def snippet(value, limit):
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + " [truncated]"


class Observations:
    def __init__(self, tools):
        self.tools = tools
        self.entries = []
        self.phase = "execute"
        self.docs = set()
        self.allowed = None

    def dispatch(self, name, args):
        if name != "call_api":
            return self.tools.dispatch(name, args)
        app, api = args.get("app"), args.get("api")
        write = self.tools.is_write(app, api)
        if write and (self.phase == "verify" or self.allowed is not None and f"{app}.{api}" not in self.allowed):
            raise ToolError("This write is outside the reviewed plan or current read-only phase.")
        if write and self.phase == "repair":
            # Do not retry ambiguous or already attempted writes with the same payload.
            key = (app, api, snippet(args.get("arguments"), 16000))
            if key in self.docs:
                raise ToolError("This exact write has already been attempted.")
        if write:
            self.docs.add((app, api, snippet(args.get("arguments"), 16000)))
        event = {"id":len(self.entries)+1,"phase":self.phase,"operation":f"{app}.{api}","write":write,
                 "arguments":snippet(args.get("arguments"),1000)}
        self.entries.append(event)
        try:
            result = self.tools.dispatch(name,args)
        except ToolError:
            event["ok"] = False
            raise
        event.update(ok=True, observation=snippet(result, 1400))
        return result

    def context(self):
        return json.dumps(self.entries,ensure_ascii=False)


@contextmanager
def tranche(budget, turns, calls):
    old = budget.max_model_turns, budget.max_app_calls
    budget.max_model_turns=min(old[0],budget.model_turns+turns)
    budget.max_app_calls=min(old[1],budget.app_calls+calls)
    try:
        yield
    finally:
        budget.max_model_turns,budget.max_app_calls=old


def structured(model,budget,name,prompt,body,properties,required):
    if budget.model_turns>=budget.max_model_turns:
        raise ToolError("Model budget exhausted")
    budget.model_turns+=1
    response, usage=model([{"role":"system","content":prompt},{"role":"user","content":body}],
                          [tool_spec(name,name,properties,required)])
    if usage:
        budget.input_tokens+=usage["prompt_tokens"]
        budget.output_tokens+=usage["completion_tokens"]
        budget.turns_with_usage+=1
    calls=response.get("tool_calls") or []
    if len(calls)!=1 or calls[0]["function"]["name"]!=name:
        raise ToolError("Malformed structured decision")
    try:
        value=json.loads(calls[0]["function"]["arguments"])
    except ValueError as error:
        raise ToolError("Invalid tool payload") from error
    if not isinstance(value,dict) or not set(required)<=value.keys():
        raise ToolError("Missing decision fields")
    return value


def workflow(model, obs, instruction, time, apps, budget, catalog):
    execution=dict(instruction=instruction,task_time=time,apps=apps,budget=budget)
    detail={}
    text={"type":"string"}
    strings={"type":"array","items":text}
    question=json.dumps({"request":instruction,"operations":catalog},ensure_ascii=False)
    try:
        plan=structured(model,budget,"plan","Design a testable completion contract BEFORE execution. Cover every material user constraint including quantities, conditional preferences, exceptions, scope, preservation and required follow-up. Identify initial evidence to capture and independent public reads to establish completion. Use no hidden state. List ONLY scoped write endpoints needed (qualified app.operation), including any required intermediate and restoration writes. Never guess object IDs.",question,
                        {"conditions":strings,"initial_reads":strings,"allowed_writes":strings,"procedure":text},
                        ["conditions","initial_reads","allowed_writes","procedure"])
        detail["plan"]=plan
        for key in ("conditions","initial_reads","allowed_writes"):
            if not isinstance(plan[key],list) or not all(isinstance(v,str) and v.strip() for v in plan[key]):
                raise ToolError("Invalid plan list")
        if not plan["conditions"]:
            raise ToolError("No completion criteria")
        review=structured(model,budget,"review","Compare this plan with the original request. Veto a concrete unauthorized effect, missing requirement, or unsupported assumption. Allow discovery by public reads. Judge the plan, not whether execution has already finished.",
                          json.dumps({"request":instruction,"plan":plan}),{"allow":{"type":"boolean"},"basis":text},["allow","basis"])
        detail["review"]=review
        if review["allow"] is not True:
            return CompletionProposal(False,"Plan withheld","plan_veto"),detail
        obs.allowed=set(plan["allowed_writes"])
        with tranche(budget,budget.max_model_turns-budget.model_turns-10,budget.max_app_calls-budget.app_calls-18):
            claim=run_react(model,obs.dispatch,**execution,execution_guidance="Execute the reviewed plan. Capture the specified starting evidence before mutations; use the confirmed IDs from the live simulator. "+json.dumps(plan))
        detail["executor_claim"]=vars(claim)
        if claim.reason=="model_error":
            raise ModelError(claim.summary)

        for round_index in range(2):
            obs.phase="verify"
            start=len(obs.entries)
            with tranche(budget,7 if round_index==0 else budget.max_model_turns,16 if round_index==0 else budget.max_app_calls):
                probe=run_react(model,obs.dispatch,**execution,execution_guidance="READ-ONLY independent verification. Make fresh focused queries checking every completion criterion. Do not rely on write acknowledgments. At finish, summarize what you observed. Plan and previous evidence: "+json.dumps(plan)+obs.context())
            if probe.reason=="model_error":
                raise ModelError(probe.summary)
            verdict=structured(model,budget,"grade_observations","For each numbered criterion (starting at 1) return satisfied only if the recorded public evidence proves it, otherwise missing or unknown. Cite successful read IDs, including fresh final reads for changed state. A write acknowledgement alone is insufficient. Suggest a narrowly bounded repair only for a confirmed omission. Never repeat uncertain irreversible actions.",
                json.dumps({"request":instruction,"conditions":plan["conditions"],"observations":obs.entries,"fresh_after_id":start},ensure_ascii=False),
                {"checks":{"type":"array","items":{"type":"object","properties":{"criterion":{"type":"integer"},"status":{"enum":["satisfied","missing","unknown"],"type":"string"},"read_ids":{"type":"array","items":{"type":"integer"}},"finding":text},"required":["criterion","status","read_ids","finding"]}},"repair":text},["checks","repair"])
            checks=verdict["checks"]
            valid={e["id"] for e in obs.entries if not e["write"] and e.get("ok")}
            complete=isinstance(checks,list) and len(checks)==len(plan["conditions"]) and all(
                isinstance(c,dict) and c.get("criterion")==i and c.get("status")=="satisfied" and
                isinstance(c.get("read_ids"),list) and c["read_ids"] and all(type(v) is int and v in valid for v in c["read_ids"])
                for i,c in enumerate(checks,1))
            complete=bool(complete and any(v>start for c in checks for v in c["read_ids"]))
            detail.setdefault("verification",[]).append(verdict)
            if complete:
                return CompletionProposal(True,"Evidence checks passed","verified"),detail
            if round_index or not verdict["repair"] or not any(isinstance(c,dict) and c.get("status")=="missing" for c in checks):
                break
            if budget.max_model_turns-budget.model_turns<7 or budget.max_app_calls-budget.app_calls<5:
                break
            obs.phase="repair"
            with tranche(budget,min(6,budget.max_model_turns-budget.model_turns-5),budget.max_app_calls-budget.app_calls-4):
                correction=run_react(model,obs.dispatch,**execution,execution_guidance="Repair only a confirmed omission; do not repeat uncertain writes. Stop if unsafe. "+json.dumps(verdict)+obs.context())
            if correction.reason=="model_error":
                raise ModelError(correction.summary)
        return CompletionProposal(False,"Insufficient final evidence","incomplete"),detail
    except (ToolError,ModelError) as error:
        return CompletionProposal(False,str(error),"model_error" if isinstance(error,ModelError) else "unverifiable"),detail
