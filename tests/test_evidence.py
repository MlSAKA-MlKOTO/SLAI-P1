import copy,json,os,tempfile,unittest
from pathlib import Path
from app.business import dispatch,validate_case,assessment,fresh,ROOT
class EvidenceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.previous=os.environ.get("SHOPSHIELD_DB");os.environ["SHOPSHIELD_DB"]=str(Path(self.tmp.name)/"state.sqlite3")
 def tearDown(self):
  if self.previous is None:os.environ.pop("SHOPSHIELD_DB",None)
  else:os.environ["SHOPSHIELD_DB"]=self.previous
  self.tmp.cleanup()
 def tool(self,tool_name,**args):return dispatch({"operation":"tool","case_id":"ABNORMAL-IMAGE","tool":tool_name,"args":args})
 def test_examples_use_exact_existing_schema(self):
  for p in (ROOT/"data/examples").glob("*.json"):
   c=json.loads(p.read_text());validate_case(c)
   self.assertNotIn("case",c);self.assertNotIn("scenario",c);self.assertNotIn("turns",c)
   c["scenario"]={}
   with self.assertRaises(ValueError):validate_case(c)
 def test_amount_is_zero_and_needs_confirmation(self):
  c=json.loads((ROOT/"data/examples/abnormal_amount.json").read_text());record=fresh(c)
  self.assertEqual(assessment(record)["decision"],"APPROVE_RETURN_REFUND")
  from app.business import calculate
  self.assertEqual(calculate(record)["refund_fen"],0);self.assertEqual(calculate(record)["raw_difference_fen"],-1000)
 def test_image_must_belong_to_evidence_catalog_and_be_read_before_decision(self):
  cid="ABNORMAL-IMAGE";c=dispatch({"operation":"read","case_id":cid})["case"];eid=c["evidence_catalog"][0]["evidence_id"]
  with self.assertRaises(ValueError):dispatch({"operation":"sync_evidence","case_id":cid,"assets":[{"asset_id":"not-in-case","sha256":"abc"}]})
  dispatch({"operation":"sync_evidence","case_id":cid,"assets":[{"asset_id":eid,"sha256":"abc"}]})
  self.tool("load_skill",name="intake");self.assertEqual(self.tool("assess_request")["required_tools"],["inspect_evidence"])
  self.assertIn("error",self.tool("store_vision",asset_id="unseen",observation={}))
  self.tool("store_vision",asset_id=eid,observation={"status":"OBSERVED","clarity":"CLEAR","product_match":"MISMATCH"})
  self.assertEqual(self.tool("assess_request")["decision"],"ESCALATE_TO_MANAGER")
  record=dispatch({"operation":"read","case_id":cid});self.assertFalse(record["case"]["fulfillment"]["responsibility_confirmed"]);self.assertEqual(record["payments"],[])
 def test_unreadable_and_failed_images_request_supplement(self):
  for observation in [{"status":"ERROR"},{"status":"OBSERVED","clarity":"UNREADABLE","product_match":"UNCERTAIN"}]:
   record=fresh(json.loads((ROOT/"data/examples/abnormal_image.json").read_text()));record["vision_observations"]={"photo":observation}
   self.assertEqual(assessment(record)["decision"],"REQUEST_SUPPLEMENT_EVIDENCE")
 def test_custom_reset_restores_initial_json(self):
  c=json.loads((ROOT/"agent_input.example.json").read_text());c["case_id"]="USER-TEST";c["order_record"]["order_id"]="ORD-USER-TEST"
  dispatch({"operation":"create","case":c});record=dispatch({"operation":"reset","case_id":c["case_id"]});self.assertEqual(record["case"],c)
