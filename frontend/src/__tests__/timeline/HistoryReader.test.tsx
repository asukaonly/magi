import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { APP_EVENTS } from '@/constants/events';
import { HistoryReader } from '@/components/timeline/HistoryReader';

const transport = vi.hoisted(() => ({post:vi.fn(), get:vi.fn()}));
vi.mock('@/api/client', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/client')>(), api: transport,
}));
const result = (title: string, archived = false) => ({
  success:true, data:{
    events:[{event_id:title,title,timestamp:500,source_type:'music',content:title,summary:'',match:'title',archived,
      correction_status:'uncorrected',correction_event_id:null}],
    experiences:[], experience_search:'available', next_cursor:null,coverage:'complete',
  },
});

beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage('en');
});

function setup() {
  const choose = vi.fn();
  render(<MemoryRouter><HistoryReader onChoose={choose} onClose={vi.fn()}/></MemoryRouter>);
  const user = userEvent.setup();
  const find = async (name:string) => {
    await user.clear(screen.getByRole('searchbox'));
    await user.type(screen.getByRole('searchbox'),name);
    await user.click(screen.getByRole('button',{name:'Search'}));
  };
  return {user, choose, find};
}

it('keeps an inspectable selection across queries, scope changes and archive results', async () => {
  const {user,choose,find} = setup();
  transport.post.mockResolvedValueOnce(result('River')).mockResolvedValueOnce(result('Song')).mockResolvedValueOnce(result('Old',true));
  await find('River');
  expect(screen.queryByRole('checkbox',{name:'River'})).toBeNull();
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'River'}));
  await user.click(screen.getByRole('checkbox',{name:'Include archives'}));
  await find('Song');
  await user.click(await screen.findByRole('checkbox',{name:'Song'}));
  await find('Old');
  expect(await screen.findByText('Old')).toBeVisible();
  expect(screen.queryByRole('checkbox',{name:'Old'})).toBeNull();
  await user.click(screen.getByRole('button',{name:'Selected (2)'}));
  await user.click(screen.getByRole('button',{name:'Organize selected records (2)'}));
  expect(choose).toHaveBeenCalledWith(['River','Song']);
  await user.click(screen.getByRole('button',{name:'Remove River from selection'}));
  expect(screen.getByText('Selected (1)')).toBeVisible();
  await user.click(screen.getByRole('button',{name:'Clear selection'}));
  expect(screen.queryByText('Song')).toBeNull();
});

it('withdraws both previous selections and pending results on authority changes', async () => {
  const {user,find} = setup();
  let finish!: (value:unknown) => void;
  transport.post.mockResolvedValueOnce(result('River')).mockImplementationOnce(() => new Promise(resolve => {finish = resolve;}));
  await find('River');
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'River'}));
  await find('Song');
  await user.click(screen.getByRole('button',{name:'Selected (1)'}));
  expect(screen.getByText('River')).toBeVisible();
  act(() => {window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED));});
  await act(async () => {finish(result('Revoked'));});
  expect(screen.queryByText('River')).toBeNull();
  expect(screen.queryByText('Revoked')).toBeNull();
  expect(screen.getByRole('alert')).toBeVisible();
});

it('distinguishes no results from unavailable experience search and rejects invalid status', async () => {
  const {find} = setup();
  const data = {...result('River').data,events:[]};
  transport.post.mockResolvedValueOnce({success:true,data:{...data,experience_search:'unavailable'}})
    .mockResolvedValueOnce({success:true,data:{...data,experience_search:'maybe'}});
  await find('River');
  expect(await screen.findByText(/Experience search is unavailable/)).toBeVisible();
  expect(screen.queryByText(/No matching records or experiences/)).toBeNull();
  await find('Something');
  expect(await screen.findByRole('alert')).toBeVisible();
});
