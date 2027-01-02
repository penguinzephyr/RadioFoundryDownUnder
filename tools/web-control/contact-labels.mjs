// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2027 Rodney Grech
// Reuse the editor's decoder rather than maintaining another contact wire parser.
import {pathToFileURL} from 'node:url';
import {readFileSync} from 'node:fs';
const {CONTACTS,CONTACT_SIZE,LIMITS,decodeContact}=await import(pathToFileURL(process.argv[2]).href);
if(process.argv.includes('--layout'))console.log(JSON.stringify({start:CONTACTS,size:CONTACT_SIZE,count:LIMITS.contacts}));
else{
 const bytes=readFileSync(0),groups={},units={};
 for(let i=0;i+CONTACT_SIZE<=bytes.length;i+=CONTACT_SIZE){
  const c=decodeContact(bytes.subarray(i,i+CONTACT_SIZE));
  if(c?.name?.trim()){
   const out=c.type==='group'?groups:c.type==='private'?units:null;
   if(out&&!out[c.id])out[c.id]=c.name.trim();
  }
 }
 console.log(JSON.stringify({groups,units}));
}
