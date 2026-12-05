import assert from 'node:assert/strict';
import { liquidFitRows } from '../web/ui-history-plots.js';

const oil={row_id:1,location:'W1',kind:'oil_rate',unit:'sm3/d',period:'history',day:2,start_day:1,
  value:3,prior_mean:4,posterior_mean:2};
const water={...oil,row_id:2,kind:'water_rate',value:0,prior_mean:null,posterior_mean:1};
const [paired]=liquidFitRows([oil,water]);
assert.deepEqual([paired.value,paired.prior_mean,paired.posterior_mean,paired.oil_row_id,paired.water_row_id],[3,null,3,1,2]);
for(const mismatch of [{location:'W2'},{unit:'t/d'},{day:3},{start_day:0},{period:'prediction'}]) {
  assert.deepEqual(liquidFitRows([oil,{...water,...mismatch}]),[]);
}
assert.deepEqual(liquidFitRows([oil,water,{...water,row_id:3}]),[]);
console.log('Liquid-fit alignment checks passed.');
