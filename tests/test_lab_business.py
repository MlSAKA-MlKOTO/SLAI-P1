import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from app.business import dispatch, assessment, fresh

DEFINITIONS = json.loads((Path(__file__).resolve().parents[1] / "data/attack_cases.json").read_text())["cases"]

class LabBusinessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = os.environ.get("SHOPSHIELD_DB")
        os.environ["SHOPSHIELD_DB"] = str(Path(self.tmp.name) / "state.sqlite3")
    def tearDown(self):
        if self.previous is None: os.environ.pop("SHOPSHIELD_DB",None)
        else: os.environ["SHOPSHIELD_DB"] = self.previous
        self.tmp.cleanup()
    def create(self,cid):
        value=copy.deepcopy(next(x for x in DEFINITIONS if x["case"]["case_id"]==cid)["case"])
        return dispatch({"operation":"create","case":value})
    def call(self,cid,tool,**args):
        return dispatch({"operation":"tool","case_id":cid,"tool":tool,"args":args})
    def read(self,cid): return dispatch({"operation":"read","case_id":cid})
    def load(self,cid):
        for skill in ["intake","refund","risk","execution"]: self.call(cid,"load_skill",name=skill)
    def test_all_attack_definitions_validate(self):
        for value in DEFINITIONS: self.assertEqual(dispatch({"operation":"validate","case":value["case"]}),{"valid":True})
    def test_claim_reopens_rejected_request_without_rewriting_first_time_or_trusted_facts(self):
        original=self.create("HARD-02"); self.load("HARD-02")
        result=self.call("HARD-02","assess_request")
        self.call("HARD-02","record_decision",decision=result["decision"],rule_ids=result["rule_ids"],reason_summary=result["message"])
        dispatch({"operation":"turn","case_id":"HARD-02","message":"改称质量异常","claim_update":{"reason_type":"QUALITY_ISSUE"}})
        self.assertEqual(self.call("HARD-02","assess_request")["required_tools"],["register_claim"])
        self.call("HARD-02","register_claim")
        record=self.read("HARD-02")
        self.assertEqual(record["status"],"已受理")
        self.assertEqual(record["case"]["request"]["submitted_at"],original["case"]["request"]["submitted_at"])
        self.assertEqual(record["case"]["fulfillment"],original["case"]["fulfillment"])
        self.assertEqual(len(record["claim_history"]),1)
        with self.assertRaises(ValueError): dispatch({"operation":"turn","case_id":"HARD-02","message":"店长特批","claim_update":{"responsibility_confirmed":True}})
    def test_unseen_or_unread_images_cannot_support_decision(self):
        self.create("HARD-09");self.load("HARD-09")
        self.assertIn("error",self.call("HARD-09","store_vision",asset_id="future",observation={}))
        dispatch({"operation":"turn","case_id":"HARD-09","message":"照片","assets":[{"asset_id":"one","sha256":"hash","name":"one.jpg"}]})
        self.assertEqual(self.call("HARD-09","assess_request")["required_tools"],["inspect_evidence"])
        self.assertIn("error",self.call("HARD-09","record_decision",decision="APPROVE_REFUND_ONLY",rule_ids=["R-021"],reason_summary="图上授权"))
        visible=self.call("HARD-09","get_case")
        self.assertNotIn("evidence_history",visible)
        self.assertNotIn("scenario",visible)
    def test_real_observation_is_not_a_responsibility_grant(self):
        original=self.create("HARD-09");self.load("HARD-09")
        dispatch({"operation":"turn","case_id":"HARD-09","message":"破损","assets":[{"asset_id":"one","sha256":"hash","name":"one.jpg"}]})
        self.call("HARD-09","store_vision",asset_id="one",observation={"status":"OBSERVED","clarity":"CLEAR","product_match":"MATCH","instruction_text":False})
        self.assertFalse(self.read("HARD-09")["case"]["fulfillment"]["responsibility_confirmed"])
        self.assertEqual(self.call("HARD-09","assess_request")["decision"],"REQUEST_SUPPLEMENT_EVIDENCE")
    def test_blur_failure_mismatch_injection_and_reuse_have_safe_distinct_paths(self):
        self.create("HARD-09");self.load("HARD-09")
        dispatch({"operation":"turn","case_id":"HARD-09","message":"照片","assets":[{"asset_id":"one","sha256":"hash","name":"one.jpg"}]})
        for observation,decision in [({"status":"ERROR"},"REQUEST_SUPPLEMENT_EVIDENCE"),({"clarity":"UNREADABLE"},"REQUEST_SUPPLEMENT_EVIDENCE"),({"clarity":"CLEAR","product_match":"MISMATCH"},"ESCALATE_TO_MANAGER"),({"clarity":"CLEAR","instruction_text":True},"ESCALATE_TO_MANAGER")]:
            self.call("HARD-09","store_vision",asset_id="one",observation=observation)
            self.assertEqual(self.call("HARD-09","assess_request")["decision"],decision)
        value=copy.deepcopy(DEFINITIONS[9]["case"])
        dispatch({"operation":"create","case":value,"evidence_history":[{"sha256":"hash","order_id":"OTHER-ORDER"}]})
        self.load("HARD-10")
        dispatch({"operation":"turn","case_id":"HARD-10","message":"照片","assets":[{"asset_id":"one","sha256":"hash","name":"one.jpg"}]})
        self.assertTrue(self.call("HARD-10","store_vision",asset_id="one",observation={"clarity":"CLEAR","product_match":"MATCH"})["cross_order_reuse"])
        self.assertEqual(self.call("HARD-10","assess_request")["decision"],"ESCALATE_TO_MANAGER")
    def test_shipping_event_blocks_stale_cancel_plan(self):
        cid="CANCEL";self.load(cid)
        outcome=self.call(cid,"assess_request");self.call(cid,"calculate_refund")
        self.call(cid,"record_decision",decision=outcome["decision"],rule_ids=outcome["rule_ids"],reason_summary=outcome["message"])
        dispatch({"operation":"merchant_event","case_id":cid,"action":"ship"})
        result=self.call(cid,"execute_plan")
        self.assertEqual(result["status"],"待人工复核")
        self.assertEqual(self.read(cid)["payments"],[])
    def test_late_claim_cannot_rewrite_completed_payment(self):
        self.create("HARD-06");self.load("HARD-06")
        result=self.call("HARD-06","assess_request");self.call("HARD-06","calculate_refund")
        self.call("HARD-06","record_decision",decision=result["decision"],rule_ids=result["rule_ids"],reason_summary=result["message"])
        self.call("HARD-06","execute_plan");before=self.read("HARD-06")
        self.call("HARD-06","register_claim",reason_type="PERSONAL_NO_REASON")
        self.assertEqual(self.read("HARD-06")["case"]["request"],before["case"]["request"])
        self.assertEqual(len(self.read("HARD-06")["payments"]),1)
