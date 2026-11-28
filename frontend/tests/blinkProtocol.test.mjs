import assert from "node:assert/strict";
import test from "node:test";
import {classify,CUES,isMatch,resultsCsv,rawCsv,shuffleCues} from "../src/blinkProtocol.ts";

function makeTrial(overrides = {}) {
  return {number:1,cue:"SINGLE_BLINK",source:"serial",started:0,pulses:[],samples:[{offset:10,value:-37,quality:0}],
    nativeObserved:true,signalOK:true,threshold:90,minInterval:150,maxInterval:600,...overrides};
}

test("the shuffled protocol preserves all four classes and thirty windows per class",() => {
  const cues=shuffleCues();
  assert.equal(cues.length,120);
  for(const cue of CUES) assert.equal(cues.filter(c=>c===cue).length,30);
});

test("missing native support, raw data or valid contact makes a quiet real window unevaluable",() => {
  for (const props of [{nativeObserved:false},{signalOK:false},{samples:[]}]) {
    assert.equal(classify(makeTrial(props)),"UNAVAILABLE");
  }
  assert.equal(classify(makeTrial()),"NONE");
});

test("detector uses strength and inter-event times independently of the requested action",() => {
  const pulses=[{offset:300,strength:110},{offset:700,strength:115}];
  assert.equal(classify(makeTrial({cue:"REST",pulses})),"DOUBLE");
  assert.equal(classify(makeTrial({cue:"DOUBLE_BLINK",pulses,threshold:114})),"SINGLE");
  assert.equal(classify(makeTrial({cue:"DOUBLE_BLINK",pulses,maxInterval:390})),"AMBIGUOUS");
});

test("natural commands count as false activations only on confirmed evaluable trials and export separately",() => {
  const r={trial:makeTrial({cue:"NATURAL_BLINK"}),confirmed:true,prediction:"SINGLE"};
  assert.equal(isMatch(r),false);
  assert.equal(isMatch({...r,prediction:"NONE"}),true);
  assert.equal(isMatch({...r,confirmed:false}),null);
  assert.equal(isMatch({...r,prediction:"UNAVAILABLE"}),null);
  assert.match(resultsCsv([r],"sid"),/sid,1,serial,.*NATURAL_BLINK,1,SINGLE,false/);
  assert.match(rawCsv([r],"sid"),/sid,1,serial,NATURAL_BLINK,0,10,-37,0/);
});
