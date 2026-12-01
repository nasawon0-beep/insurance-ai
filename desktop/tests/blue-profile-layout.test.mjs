import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const customers=fs.readFileSync(new URL('../src/Customers.tsx',import.meta.url),'utf8');
const css=fs.readFileSync(new URL('../src/styles/blue.css',import.meta.url),'utf8');
test('one icon menu above the KPIs opens all six customer panels',()=>{
 assert.equal(customers.match(/role="tablist"/g)?.length, 1);
 assert.ok(customers.indexOf('role="tablist"') < customers.indexOf('className="customer-kpi"'));
 for(const tab of ['basic','policies','coverage','consultations','ask','audit']) {
   assert.ok(customers.includes(`["${tab}",`));
   assert.ok(customers.includes(`id="panel-${tab}"`));
 }
 assert.match(customers,/<NavIcon name=\{icon\}/);
 assert.match(customers,/aria-selected=\{activeTab === tab\}/);
 assert.match(customers,/className="customer-overview"/);
 assert.match(customers,/detail\.first_registered_ym/);
 assert.match(css,/\.customers-detail-tabs\s*\{[^}]*repeat\(auto-fit,/);
});
