import React from 'react';
import {afterEach,expect,test,vi} from 'vitest';
import {cleanup,render,screen,waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {App} from './main.jsx';
afterEach(()=>{cleanup();vi.unstubAllGlobals();});

test('upload, select target, explicitly approve, execute and view observed evidence',async()=>{
 const user=userEvent.setup();
 let review={review_id:'review-1',revision:1,target_id:null,approved_revision:null,questions:[],plan:{cases:[{name:'Read health',request:{method:'GET',path:'/health'},expected_behavior:[{description:'Status 200',requirement_reference:'Rule',status_code:200,json_assertions:[]}]}]}};
 const calls=[];
 vi.stubGlobal('fetch',vi.fn(async(path,options={})=>{calls.push([path,options]);let body;
 if(path==='/config')body={runner:'http',execution_scope:'Authorized test target'};
 else if(path==='/targets')body=[{id:'staging',origin:'https://example.test'}];
 else if(path==='/upload')body={review_id:'review-1'};
 else if(path==='/reviews/review-1')body=review;
 else if(path.endsWith('/target'))body=review={...review,revision:2,target_id:'staging'};
 else if(path.endsWith('/approve'))body=review={...review,approved_revision:2};
 else if(path.endsWith('/execute'))body={job_id:'job-1'};
 else body={job_id:'job-1',target_id:'staging',revision:2,status:'completed',summary:{passed:1},results:[]};
 return {ok:true,json:async()=>body};
 }));
 render(<App/>);
 await user.click(screen.getByRole('button',{name:/Open workspace/}));
 await user.upload(await screen.findByLabelText('OpenAPI specification'),new File(['{}'],'api.json',{type:'application/json'}));
 await user.type(screen.getByLabelText('Business rules'),'Health returns 200');
 await user.click(screen.getByRole('button',{name:/Generate test plan/}));
 await screen.findByText('Proposed test plan');
 expect(screen.getByRole('button',{name:/Execute approved tests/}).disabled).toBe(true);
 await user.selectOptions(screen.getByLabelText('Execution target'),'staging');
 await waitFor(()=>expect(screen.getByText(/Revision 2/)).toBeTruthy());
 expect(screen.getByRole('button',{name:'Approve this revision'}).disabled).toBe(true);
 await user.click(screen.getByRole('checkbox'));
 await user.click(screen.getByRole('button',{name:'Approve this revision'}));
 await waitFor(()=>expect(screen.getByRole('button',{name:/Execute approved tests/}).disabled).toBe(false));
 await user.click(screen.getByRole('button',{name:/Execute approved tests/}));
 await screen.findByText('Execution report');
 const approval=calls.find(([path])=>path.endsWith('/approve'));
 expect(JSON.parse(approval[1].body)).toEqual({revision:2,approve:true});
 expect(calls.some(([path])=>path==='/executions/job-1')).toBe(true);
});

test('authentication failure is visible and does not open a workspace',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>({ok:false,json:async()=>({detail:'Access token is invalid.'})})));
 render(<App/>);
 await userEvent.click(screen.getByRole('button',{name:/Open workspace/}));
 expect(await screen.findByRole('alert')).toBeTruthy();
 expect(screen.queryByText('Define the contract')).toBeNull();
});
