import {test} from "node:test";import assert from "node:assert/strict";import {draftInstance,localProfile,readiness,appearance,restoreState,createState} from "./instance.mjs";
const id="01234567-89ab-4cde-8f01-23456789abcd";
const sample={name:"Моя сборка",gameVersion:"26.3",loader:"fabric",loaderVersion:"0.20.1"};
test("stable ID independent of display name",()=>{const a=draftInstance(sample,()=>id);assert.equal(a.id,id);assert.equal(draftInstance({...sample,name:"Другая"},()=>id).id,id)});
test("create validates loader and names",()=>{assert.throws(()=>draftInstance({...sample,loader:"other"},()=>id));assert.throws(()=>draftInstance({...sample,name:"\n"},()=>id));assert.throws(()=>draftInstance({...sample,loaderVersion:""},()=>id))});
test("local profile only library management",()=>{const p=localProfile("MyUser");assert.equal(p.entitlement,"unverified");assert.deepEqual(p.capabilities,["manage-library"]);assert.equal(readiness(draftInstance(sample,()=>id),p).ready,false)});
test("appearance bounded",()=>{assert.deepEqual(appearance({blur:90,opacity:-2,strength:Infinity,accent:"bad",motion:"bad"}),{blur:40,opacity:0,strength:0,accent:"#d976cc",motion:"soft"})});
test("restored state ignores injected status/entitlement and dedupes",()=>{const a=draftInstance(sample,()=>id);const v=restoreState(JSON.stringify({instances:[{...a,status:"ready"},a],profile:{kind:"local",nickname:"User123",entitlement:"owned"}}));assert.equal(v.instances.length,1);assert.equal(v.instances[0].status,"draft");assert.equal(v.profile.entitlement,"unverified")});
test("bad persisted data resets",()=>assert.deepEqual(restoreState("{"),createState()));
