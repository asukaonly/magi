import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { openSealed, sealSelection, sealedPage } from '@/api/modules/timelineSeals';
import { SealedRecords, SealAction } from '@/components/timeline/album/SealedRecords';
import { APP_EVENTS } from '@/constants/events';
import { useChatShellStore } from '@/stores';

const transport = vi.hoisted(() => ({post: vi.fn()}));
vi.mock('@/api/client', async original => ({...await original<typeof import('@/api/client')>(),api:transport}));
const item = {seal_id:'a'.repeat(32),timestamp:1720000000,source:'chat'};
const opened = {...item,content:'remember that bench',correction_status:'uncorrected'};
const page = {items:[item],next_cursor:null};
const button = (name: string) => screen.getByRole('button', {name});
beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage('en');
});
afterEach(() => useChatShellStore.setState({timelineDatesOnly:false}));

it('only accepts matching selection sizes and permits two sides of one sealed turn', async () => {
  await expect(sealSelection(['a', 'a'])).rejects.toThrow();
  expect(transport.post).not.toHaveBeenCalled();
  for (const invalid of [{selected: 3, sealed: 2}, {selected: 2, sealed: 3}, {selected: 2, sealed: 0}]) {
    transport.post.mockResolvedValueOnce(invalid);
    await expect(sealSelection(['a', 'b'])).rejects.toThrow();
  }
  transport.post.mockResolvedValueOnce({selected: 2, sealed: 1});
  await expect(sealSelection(['a', 'b'])).resolves.toBe(1);
});

it('explains turn scope, lets the reader back out and sends only the original ID', async () => {
  transport.post.mockResolvedValueOnce({seal_id:item.seal_id});
  const closed = vi.fn();
  const changed = vi.fn();
  window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED,changed);
  render(<MemoryRouter initialEntries={['/timeline']}>
    <SealAction source="chat" eventId="original" onSealed={closed}/>
  </MemoryRouter>);
  await userEvent.click(button('Seal this record'));
  expect(screen.getByText(/matching reply/)).toBeVisible();
  expect(button('Dates only')).toBeVisible();
  await userEvent.click(button('Cancel'));
  expect(transport.post).not.toHaveBeenCalled();
  await userEvent.click(button('Seal this record'));
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button',{name:'Seal this record'}));
  expect(transport.post).toHaveBeenCalledWith('/timeline/seals',{event_id:'original'});
  expect(closed).toHaveBeenCalledOnce();
  expect(changed).toHaveBeenCalledOnce();
  window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED,changed);
});

it('keeps text behind an explicit open action separate from restoring', async () => {
  transport.post.mockResolvedValueOnce(page).mockResolvedValueOnce(opened).mockResolvedValueOnce({ok:true});
  render(<MemoryRouter><SealedRecords/></MemoryRouter>);
  expect(transport.post).not.toHaveBeenCalled();
  await userEvent.click(button('Sealed records'));
  const open = await screen.findByRole('button',{name:'Read text'});
  expect(transport.post).toHaveBeenCalledOnce();
  expect(screen.queryByText(opened.content)).toBeNull();
  await userEvent.click(open);
  expect(await screen.findByText(opened.content)).toBeVisible();
  await userEvent.click(button('Restore'));
  expect(screen.queryByText(opened.content)).toBeNull();
  expect(transport.post).toHaveBeenCalledTimes(2);
  await userEvent.click(button('Restore this record'));
  expect(transport.post).toHaveBeenLastCalledWith('/timeline/seals/release',{seal_id:item.seal_id});
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('cannot reopen a withdrawn item from a late response', async () => {
  let finish!: (row:typeof opened) => void;
  transport.post.mockResolvedValueOnce(page).mockImplementationOnce(() => new Promise(resolve => { finish=resolve; }));
  render(<MemoryRouter><SealedRecords/></MemoryRouter>);
  await userEvent.click(button('Sealed records'));
  fireEvent.click(await screen.findByRole('button',{name:'Read text'}));
  await waitFor(() => expect(finish).toBeDefined());
  act(() => {window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED,{detail:{resource:'memory'}}));});
  await act(async () => finish(opened));
  expect(screen.queryByText(opened.content)).toBeNull();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(transport.post.mock.calls[1][2].signal.aborted).toBe(true);
});

it('rejects a body on the shelf, a wrong item and repeated IDs', async () => {
  const signal=new AbortController().signal;
  transport.post.mockResolvedValueOnce({...page,items:[opened]})
    .mockResolvedValueOnce({...page,items:[item,item]}).mockResolvedValueOnce({...opened,timestamp:3});
  await expect(sealedPage(null,signal)).rejects.toThrow();
  await expect(sealedPage(null,signal)).rejects.toThrow();
  await expect(openSealed(item,signal)).rejects.toThrow();
});
