// @vitest-environment jsdom
import React from 'react';
import {afterEach,describe,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,cleanup} from '@testing-library/react';
import {ComponentCenter} from './ComponentCenter';
import * as requests from '../lib/api';
afterEach(()=>{vi.restoreAllMocks();cleanup()});
function setup(){
 const items=['ffmpeg','blender','wan22_ti2v_5b_q5','umt5_xxl_q4','wan22_vae'].map(id=>({id,title:id,path:'D:/models/'+id,size:1024,free:10*2**30,need:10000,volume:'disk',source:'example.invalid',blocked:'',found:id==='ffmpeg'}));
 const api=vi.spyOn(requests,'apiRequest').mockImplementation(async url=>url.endsWith('/components')?{items,recommended:['blender'],directors:[],root:'D:/models'}:{status:'idle'});
 render(<ComponentCenter/>);return api;
}
describe('Setup',()=>{
 it('waits for confirmation and skips existing tools',async()=>{
  const api=setup();fireEvent.click(await screen.findByRole('button',{name:'blender kur'}));
  expect(screen.queryByRole('button',{name:'ffmpeg kur'})).toBeNull();
  expect(api.mock.calls.some(([u])=>u.endsWith('/install'))).toBe(false);
  fireEvent.click(screen.getByText('Onayla ve kur'));
  const sent=api.mock.calls.find(([u])=>u.endsWith('/install'))!;
  expect(JSON.parse(String(sent[1]?.body))).toEqual({ids:['blender'],confirm:true,targets:{blender:'D:/models/blender'}});
 });
 it('includes missing dependencies and supports cancel',async()=>{
  const api=setup();fireEvent.click(await screen.findByRole('button',{name:'wan22_ti2v_5b_q5 kur'}));
  expect(screen.getByRole('dialog').textContent).toContain('3 bileşen');
  fireEvent.click(screen.getByText('Vazgeç'));
  expect(api.mock.calls.some(([u])=>u.endsWith('/install'))).toBe(false);
 });
});
