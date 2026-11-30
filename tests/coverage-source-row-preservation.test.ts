import test from 'node:test';
import assert from 'node:assert/strict';
import {hasOlderReportContracts, selectPolicyForImport, selectReviewedPolicyCoverages} from '../desktop/src/coverageDocument.ts';

test('legacy undated contracts require evidence from the same report before holding a duplicate', () => {
  const linked = [{start_date: null, coverages: [{source_hash: 'same-file'}]}];
  assert.equal(hasOlderReportContracts('same-file', linked), true);
  assert.equal(hasOlderReportContracts('new-file', linked), false);
  assert.equal(hasOlderReportContracts('same-file', [{...linked[0], start_date: '2026-01-01'}]), false);
});

test('an unidentified vehicle stays in review while identified contracts can be saved', () => {
  const candidate = {insurer: '합성보험', identity_review_required: true};
  assert.equal(selectPolicyForImport(candidate), false);
  assert.equal(selectPolicyForImport({...candidate, policy_number: 'EXAMPLE-123'}), true);
  assert.equal(selectPolicyForImport({insurer: '합성보험', product_name: '테스트상품'}), true);
});

test('physical source rows survive missing insurer while aggregate summaries stay excluded',()=>{
  const physical={insurer:null,rider_name:'SYNTHETIC',source_type:'contract_ledger',source_occurrence_key:'ledger:fixture:2:0:3',source_page:2,source_row:3};
  const rows=selectReviewedPolicyCoverages({policy_coverages:[physical,{rider_name:'summary',source_type:'summary'},{rider_name:'unproven',insurer:null}]});
  assert.deepEqual(rows,[physical]);
});
