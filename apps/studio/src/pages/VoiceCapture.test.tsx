// @vitest-environment jsdom
import {it,expect,vi} from 'vitest';
import {render,fireEvent,waitFor} from '@testing-library/react';
import {VoiceCapture} from './VoiceCapture';
import {api} from '../lib/api';

it('requires consent per sample and keeps automation opt-in',async()=>{
  URL.createObjectURL=()=> 'blob:test';
  URL.revokeObjectURL=()=>{};
  const send=vi.spyOn(api,'createVoiceClone').mockRejectedValue(new Error('Örnek çok kısa'));
  const ui=render(<VoiceCapture saved={vi.fn()}/>);
  const choose=()=>fireEvent.change(ui.getByLabelText('Örnek ses'),{target:{files:[new File(['x'],'a.wav')]}});
  const save=ui.getByText('Kaliteyi kontrol et ve profili kaydet') as HTMLButtonElement;
  choose();
  fireEvent.change(ui.getByLabelText('Profil adı'),{target:{value:'Deneme'}});
  expect(save.disabled).toBe(true);
  fireEvent.click(ui.getAllByRole('checkbox')[0]);
  expect(save.disabled).toBe(false);
  choose();
  expect(save.disabled).toBe(true);
  fireEvent.click(ui.getAllByRole('checkbox')[0]);
  fireEvent.click(save);
  await waitFor(()=>expect(ui.getByRole('status').textContent).toContain('çok kısa'));
  expect(send.mock.calls[0][0].get('allow_in_automation')).toBe('false');
  send.mockRestore();
  ui.unmount();
});
