import assert from 'node:assert/strict';
import {projectPath, pathSegments, pathsForEdge, pathColors, planSegments} from '../web/v4-path-workbench.js';
const path = {id:'A/B/primary', indices:[[90,25,11],[91,25,11],[91,25,12]],
  crossings:[{edge_id:'flow:0:1'},{edge_id:null}]};
assert.deepEqual(projectPath(path.indices,'IL-XL'),[[90,25],[91,25],[91,25]]);
assert.deepEqual(projectPath(path.indices,'IL-k'),[[90,11],[91,11],[91,12]]);
assert.deepEqual(projectPath(path.indices,'XL-k'),[[25,11],[25,11],[25,12]]);
assert.deepEqual(pathSegments(path).xyz,[25,90,11,25,91,11,25,91,11,25,91,12]);
assert.equal(pathSegments(path).ids.length,2);
assert.deepEqual(pathsForEdge([path,{id:'x',crossings:[]}],'flow:0:1'),[path.id]);
console.log('Verified exact 2D projections, native 3D ordering and registered path-edge lookup');

const paths = [path,{id:'x'},{id:'A/C/primary'}];
assert.deepEqual(pathColors(paths),pathColors([...paths].reverse()));
assert.equal(new Set(pathColors(paths).values()).size,paths.length);
assert.deepEqual(planSegments({samples:[
  {plan:[1,2]}, {plan:[2,3]}, {plan:null}, {plan:[3,4]}, {plan:[4,5]},
]}), [[[1,2],[2,3]], [[3,4],[4,5]]]);
