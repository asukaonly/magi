import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { experienceApi } from '@/api/modules/timelineExperiences';
import { clearPrivateResourceAccessCache } from '@/api/modules/privateResources';
import { APP_EVENTS } from '@/constants/events';
import ExperienceDetailPage from '@/pages/timeline/ExperienceDetailPage';
import ExperiencesPage from '@/pages/timeline/ExperiencesPage';
import { centerLocalStorage, setCenterStorageScope } from '@/runtime/center-storage';
import { getRuntimeConfig } from '@/runtime/config';
import { sourceBindingKey } from '@/lib/sourceIdentity';
import i18n from '@/i18n';

const transport = vi.hoisted(() => ({get:vi.fn(), post:vi.fn(), status:vi.fn()}));
vi.mock('@/api/client', async original => ({
  ...await original<typeof import('@/api/client')>(), api: transport,
}));
vi.mock('@/api/modules/sources', () => ({sourcesApi:{getStatus:transport.status}}));

const event = {event_id:'photo1', timestamp:1794000000, source:'photo_library', content_preview:'Bridge at dusk'};
const photo = {...event, connection_id:'local-photos', asset_ref:'source-object://photo1.' + 'a'.repeat(64), location:'Kyoto'};
const account = {
  source_name:photo.source, connection_id:photo.connection_id, plugin_id:'library-connector',
  connection_revision:1, connection_display_name:'Family', display_name:'Local Photos', enabled:true,
};
const other = {...event, event_id:'note1', source:'manual_entry', content_preview:'A quiet day'};
const attachment = {...other, asset_ref:'manual-entry-asset://' + 'b'.repeat(64) + '.jpg'};
const demo = {
  experience_id:'trip', progress:'completed', status:'active', version:'v1', annotation_revision:'b'.repeat(64),
  structure_revision:1, decision_revision:1, review_rejected:false, excluded_event_ids:[], excluded_evidence:[],
  display_title:'Rail trip', title_correction_status:'uncorrected', user_pinned:false, time_start:event.timestamp,
  time_end:event.timestamp, source_event_ids:['photo1','note1'], source_event_count:2, cover_candidates:[photo],
  chapters:[{chapter_id:'day', title:'First day', summary:'Walk to the river.', event_ids:['photo1']}],
  reading_sections:[
    {chapter_id:'day',count:1,records:[event],images:[photo]},
    {chapter_id:null,count:1,records:[other]},
  ],
};
const second = {...photo, event_id:'photo2', asset_ref:'source-object://photo2.'+'f'.repeat(64)};
const withTwoPhotos = {...demo,source_event_ids:['photo1','photo2'],source_event_count:2,cover_candidates:[photo,second],
  latest_evidence:event,chapter_titles:['First day'],chapters:[{...demo.chapters[0],event_ids:['photo1','photo2']}],
  reading_sections:[{...demo.reading_sections[0],count:2,images:[photo,second],records:[event,second]}]};
const response = (data: unknown) => ({success:true,message:'ok',data});
const show = async () => {
  const router = createMemoryRouter([{path:'/timeline/experiences/:id',element:<ExperienceDetailPage/>}],
    {initialEntries:['/timeline/experiences/trip']});
  render(<RouterProvider router={router}/>);
  return screen.findByTestId('experience-cover-hero');
};
async function toggle() {
  await userEvent.click(screen.getByRole('button',{name:'Photo settings'}));
  await userEvent.click(await screen.findByRole('switch'));
  await userEvent.keyboard('{Escape}');
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
}
const issued = () => transport.post.mock.calls.map(([, request]) => String(request.asset_ref));
beforeEach(async () => {
  await i18n.changeLanguage('en');
  vi.resetAllMocks();
  clearPrivateResourceAccessCache();
  setCenterStorageScope('center-testing-photos','content');
  centerLocalStorage().clear();
  transport.status.mockResolvedValue({sources:[account]});
  transport.get.mockResolvedValue(response(demo));
  transport.post.mockImplementation(async (path:string, body:{asset_ref:string}) => {
    if (path !== '/private-resource-tickets') throw new Error('Unexpected request');
    return {data:{access_url:'/api/timeline/asset/'+encodeURIComponent(body.asset_ref)+'?resource_ticket=issued',
      expires_at_ms:Date.now()+60_000}};
  });
});
afterEach(() => centerLocalStorage().clear());

it('requires a fresh choice before expanding an experience-only permission', async () => {
  const key = 'timeline.experiencePhotos.' + encodeURIComponent(getRuntimeConfig().profileId ?? '');
  centerLocalStorage().setItem(key, JSON.stringify({sources:[{
    source:photo.source, connection:photo.connection_id, binding:sourceBindingKey(account),
  }], picks:[]}));
  await show();
  await waitFor(() => expect(transport.status).toHaveBeenCalled());
  expect(issued()).toEqual([]);
  await toggle();
  await waitFor(() => expect(issued()).toContain('thumbnail://1280/'+photo.asset_ref));
  expect(centerLocalStorage().getItem(key)).toContain('timeline-v1');
});

it.each(['sources', 'plugins'])('requires explicit consent, discloses originals and retires the preview on a %s change', async resource => {
  const header = await show();
  expect(screen.getByText('Walk to the river.')).toBeVisible();
  expect(screen.queryByText(event.content_preview)).toBeNull();
  expect(screen.getByText(other.content_preview)).toBeVisible();
  expect(issued()).toEqual([]);
  await toggle();
  await waitFor(() => expect(issued()).toContain('thumbnail://1280/'+photo.asset_ref));
  expect(issued()).not.toContain(photo.asset_ref);
  await userEvent.click(screen.getByRole('button',{name:/View original records/}));
  expect(screen.getByText(event.content_preview)).toBeVisible();
  expect(header.querySelector('img')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button',{name:/Enlarge photo/}));
  const preview = await screen.findByRole('dialog');
  expect(within(preview).getByText('Kyoto')).toBeVisible();
  expect(within(preview).getByText('View originals')).toBeVisible();
  expect(issued()).toContain(photo.asset_ref);
  expect(within(preview).getByRole('link')).toHaveAttribute('href','/timeline');
  transport.get.mockResolvedValue(response({...demo,cover_candidates:[],reading_sections:[{...demo.reading_sections[0],images:[]}]}));
  act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED,{detail:{resource}})));
  expect(document.querySelector('img[src*="resource_ticket"]')).toBeNull();
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  await screen.findByText('Walk to the river.');
  expect(screen.queryByRole('button',{name:/Enlarge photo/})).toBeNull();
  expect(document.querySelector('img[src*="resource_ticket"]')).toBeNull();
});

it('hides a disabled source immediately, does not authorize another connection, and honors new content epochs', async () => {
  await show();
  await toggle();
  expect(screen.getAllByRole('button',{name:/Enlarge photo/})).toHaveLength(1);
  const refresh = async (next: unknown) => {
    transport.get.mockResolvedValue(response(next));
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED,{detail:{resource:'memory'}})));
    await screen.findByText('Walk to the river.');
  };
  const foreign = {...photo, connection_id:'another', asset_ref:'source-object://photo1.'+'e'.repeat(64)};
  await refresh({...demo,cover_candidates:[foreign],reading_sections:[{...demo.reading_sections[0],images:[foreign]}]});
  expect(screen.queryByRole('button',{name:/Enlarge photo/})).toBeNull();
  expect(issued().some(url => url.endsWith(foreign.asset_ref))).toBe(false);
  await refresh(demo);
  await toggle();
  expect(screen.queryByRole('button',{name:/Enlarge photo/})).toBeNull();
  await toggle();
  setCenterStorageScope('center-testing-photos','new-content');
  await refresh(demo);
  expect(screen.queryByRole('button',{name:/Enlarge photo/})).toBeNull();
});

it('uses an uploaded cover independently, shows a manual attachment, and preserves readable records after failures', async () => {
  const upload = 'manual-entry-asset://'+'d'.repeat(64)+'.png';
  transport.get.mockResolvedValue(response({...demo,user_cover_asset_ref:upload,cover_candidates:[attachment],
    reading_sections:[{...demo.reading_sections[1],images:[attachment]}]}));
  const header = await show();
  await waitFor(() => expect(issued()).toContain('thumbnail://1280/'+upload));
  expect(within(header).queryByRole('button')).toBeNull();
  const thumb = screen.getByRole('button',{name:/Enlarge photo/}).querySelector('img')!;
  await waitFor(() => expect(thumb).toHaveAttribute('src'));
  const before = issued().length;
  fireEvent.error(thumb);
  await waitFor(() => expect(issued().length).toBeGreaterThan(before));
  fireEvent.error(thumb);
  expect(await screen.findByText(other.content_preview)).toBeVisible();
  expect(header.querySelector('img')).toBeInTheDocument();
});

it('frames the first member once above the title and clears the entire header image on revocation', async () => {
  transport.get.mockResolvedValue(response({...demo, source_event_ids:['photo1','photo2'], cover_candidates:[photo,second],
    reading_sections:[demo.reading_sections[0],{chapter_id:null,count:1,records:[second],images:[second]}]}));
  const header = await show();
  expect(header.querySelector('[data-cover-layout]')).toBeNull();
  await toggle();
  const image = header.querySelector('img')!;
  await waitFor(() => expect(issued()).toContain('thumbnail://1280/'+photo.asset_ref));
  expect(issued()).not.toContain('thumbnail://640/'+photo.asset_ref);
  expect(issued()).toContain('thumbnail://640/'+second.asset_ref);
  expect(issued()).not.toContain(second.asset_ref);
  expect(header.firstElementChild).toHaveAttribute('data-cover-layout','banner');
  await userEvent.click(screen.getByRole('button',{name:'Photo settings'}));
  const controls = within(await screen.findByRole('radiogroup',{name:'Cover framing'}));
  await userEvent.click(controls.getByRole('radio',{name:'Side'}));
  expect(header.firstElementChild).toHaveAttribute('data-cover-layout','side');
  await userEvent.click(controls.getByRole('radio',{name:'Lower'}));
  expect(image).toHaveStyle({objectPosition:'50% 65%'});
  await userEvent.click(controls.getByRole('radio',{name:'Bottom'}));
  await userEvent.keyboard('{Escape}');
  expect(image).toHaveStyle({objectPosition:'bottom'});
  await toggle();
  expect(header.querySelector('[data-cover-layout]')).toBeNull();
  await toggle();
  expect(header.querySelector('img')).toHaveStyle({objectPosition:'bottom'});
});

it.each([[720,1280],[1280,1280],[420,250],[1280,200]])(
  'uses a compact uncropped side image for a %ix%i cover', async (width,height) => {
    transport.get.mockResolvedValue(response({...demo,user_cover_asset_ref:attachment.asset_ref}));
    const header = await show();
    const image = header.querySelector('img')!;
    Object.defineProperties(image,{naturalWidth:{value:width},naturalHeight:{value:height}});
    fireEvent.load(image);
    expect(header.firstElementChild).toHaveAttribute('data-cover-layout','side');
    expect(image).toHaveStyle({objectFit:'contain'});
    await userEvent.click(screen.getByRole('button',{name:'Photo settings'}));
    expect(screen.queryByRole('radiogroup',{name:'Cover framing'})).toBeNull();
  },
);

it('rejects stale, mismatched and unscoped locators at the API boundary',async () => {
  for (const candidate of [
    {...photo, connection_id:undefined}, {...photo, asset_ref:'https://example.com/img.jpg'},
    {...photo, event_id:'note1'}, {...photo, event_id:'gone',asset_ref:'source-object://gone.'+'f'.repeat(64)},
    attachment,
  ]) {
    transport.get.mockResolvedValueOnce(response({...demo,reading_sections:[{...demo.reading_sections[0],images:[candidate]}]}));
    await expect(experienceApi.get('trip',false)).rejects.toThrow();
  }
  expect(issued()).toEqual([]);
});

it.each(['focus', 'visibilitychange'])('rechecks open previews on %s and drops images after access denial', async signal => {
  await show();
  await toggle();
  await userEvent.click(screen.getByRole('button',{name:/Enlarge photo/}));
  const modal = await screen.findByRole('dialog');
  await waitFor(() => expect(modal.querySelector('img')).toHaveAttribute('src'));
  const calls = issued().length;
  transport.post.mockRejectedValue(new Error('Permission revoked'));
  if (signal === 'focus') fireEvent.focus(window);
  else fireEvent(document, new Event('visibilitychange'));
  expect(modal.querySelector('img[src]')).toBeNull();
  await waitFor(() => expect(issued().length).toBeGreaterThan(calls));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByRole('button',{name:/Enlarge photo/})).toBeNull();
  expect(screen.getByText('Walk to the river.')).toBeVisible();
  await waitFor(() => expect(screen.getByRole('main')).toHaveFocus());
});

it('keeps custom cover and chapter choices independent and never transfers a selection to another binding', async () => {
  const header = await show();
  await toggle();
  await userEvent.click(screen.getByRole('button',{name:'Photo settings'}));
  const sheet = within(await screen.findByRole('dialog'));
  const covers = within(sheet.getByRole('region',{name:'Cover'}));
  await userEvent.click(covers.getByRole('button',{name:/Use photo/}));
  await userEvent.click(within(sheet.getByRole('region',{name:'First day'})).getByRole('button',{name:'Hide'}));
  await userEvent.keyboard('{Escape}');
  expect(within(header).getByRole('button',{name:/Enlarge photo/})).toBeVisible();
  expect(screen.getAllByRole('button',{name:/Enlarge photo/})).toHaveLength(1);
  const replacement = {...photo, asset_ref:'source-object://photo1.'+'f'.repeat(64)};
  transport.get.mockResolvedValue(response({...demo,cover_candidates:[replacement],
    reading_sections:[{...demo.reading_sections[0],images:[replacement]}]}));
  act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED,{detail:{resource:'memory'}})));
  await screen.findByText('Walk to the river.');
  expect(screen.queryByRole('button',{name:/Enlarge photo/})).toBeNull();
  expect(issued().some(url => url.endsWith(replacement.asset_ref))).toBe(false);
});

it('names duplicate accounts and isolates their choices in the picker and reader', async () => {
  const another = {...photo, event_id:'photo2', connection_id:'work', asset_ref:'source-object://photo2.'+'b'.repeat(64)};
  transport.status.mockResolvedValue({sources:[account, {...account, connection_id:'work'}]});
  transport.get.mockResolvedValue(response({...demo, source_event_ids:['photo1','photo2'], cover_candidates:[photo,another],
    reading_sections:[demo.reading_sections[0],{chapter_id:null,count:1,records:[another],images:[another]}]}));
  await show();
  await userEvent.click(screen.getByRole('button',{name:'Photo settings'}));
  const home = await screen.findByRole('switch',{name:/Local Photos · Family · local-photos/});
  const work = screen.getByRole('switch',{name:/Local Photos · Family · work/});
  await userEvent.click(home);
  expect(home).toBeChecked();
  expect(work).not.toBeChecked();
  await waitFor(() => expect(issued().some(ref => ref.endsWith(photo.asset_ref))).toBe(true));
  expect(issued().some(ref => ref.endsWith(another.asset_ref))).toBe(false);
  await userEvent.click(work);
  await userEvent.click(home);
  expect(work).toBeChecked();
  expect(home).not.toBeChecked();
  await userEvent.keyboard('{Escape}');
  await waitFor(() => expect(document.querySelector('img[src*="photo2"]')).toBeInTheDocument());
  expect(document.querySelector('img[src*="photo1"]')).toBeNull();
});

it.each([{connection_revision:2},{plugin_id:'replacement'},{enabled:false},{activation_required:true}])(
  'never transfers display permission while a replacement account is being verified (%o)', async change => {
    await show();
    await toggle();
    let complete!: (result:unknown) => void;
    transport.status.mockReturnValue(new Promise(resolve => { complete = resolve; }));
    transport.post.mockClear();
    const replacement = {...photo, asset_ref:'source-object://photo1.'+'f'.repeat(64)};
    transport.get.mockResolvedValue(response({...demo,cover_candidates:[replacement],
      reading_sections:[{...demo.reading_sections[0],images:[replacement]}]}));
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED,{detail:{resource:'sources'}})));
    await screen.findByText('Walk to the river.');
    await userEvent.click(screen.getByRole('button',{name:'Photo settings'}));
    expect(await screen.findByRole('switch')).toBeDisabled();
    expect(issued()).toEqual([]);
    await act(async () => complete({sources:[{...account, ...change}]}));
    expect(screen.getByRole('switch')).not.toBeChecked();
    expect(issued()).toEqual([]);
    await userEvent.click(screen.getByRole('button',{name:'Remove permission'}));
    expect(screen.queryByRole('button',{name:'Remove permission'})).toBeNull();
  },
);

it('keeps the photo sheet and its keyboard focus through unrelated plugin updates', async () => {
  const item = withTwoPhotos;
  transport.get.mockResolvedValue(response(item));
  await show();
  await toggle();
  const chapter = document.querySelector<HTMLImageElement>('main img[src*="photo2."]')!;
  Object.defineProperties(chapter,{offsetWidth:{value:208}, offsetHeight:{value:156}});
  fireEvent.load(chapter);
  const slot = chapter.closest('button')!;
  await userEvent.click(screen.getByRole('button',{name:'Photo settings'}));
  const sheet = await screen.findByRole('dialog');
  const control = within(sheet).getByRole('switch');
  control.focus();
  let finish!: (result:unknown) => void;
  transport.get.mockReturnValue(new Promise(resolve => { finish = resolve; }));
  transport.post.mockClear();
  await act(async () => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED,{detail:{resource:'plugins'}})));
  expect(sheet).toBeVisible();
  expect(sheet.querySelector('img[src]')).toBeNull();
  expect(slot).toBeInTheDocument();
  expect(slot.querySelector('img[src]')).toBeNull();
  expect(slot.querySelector('img')).not.toBeVisible();
  expect(slot.style.width).toBe('208px');
  expect(slot.style.aspectRatio).toBe('208 / 156');
  expect(issued()).toEqual([]);
  await act(async () => finish(response(item)));
  await waitFor(() => expect(sheet.querySelector('img[src]')).toBeInTheDocument());
  expect(control).toHaveFocus();
});

it('retries a previously denied visible photo once on resume without reviving forgotten events', async () => {
  await show();
  await toggle();
  transport.post.mockRejectedValue(new Error('Permission revoked'));
  fireEvent.focus(window);
  await waitFor(() => expect(screen.queryByRole('button',{name:/Enlarge photo/})).toBeNull());
  transport.post.mockClear();
  transport.post.mockImplementation(async (_, body:{asset_ref:string}) => ({data:{
    access_url:'/api/timeline/asset/'+encodeURIComponent(body.asset_ref)+'?resource_ticket=fresh', expires_at_ms:Date.now()+60_000,
  }}));
  fireEvent(document, new Event('visibilitychange'));
  fireEvent.focus(window);
  await waitFor(() => expect(document.querySelector('img[src*="fresh"]')).toBeInTheDocument(), {timeout:3000});
  expect(issued()).toHaveLength(1);
  transport.post.mockClear();
  transport.get.mockResolvedValue(response({...demo, cover_candidates:[], reading_sections:[demo.reading_sections[1]]}));
  fireEvent.focus(window);
  await waitFor(() => expect(screen.queryByRole('button',{name:'Photo settings'})).toBeNull(), {timeout:3000});
  expect(issued()).toEqual([]);
}, 10000);

it('uses the same automatic cover on the shelf and in the reader, deduplicating the first chapter',async () => {
  const item = withTwoPhotos;
  transport.get.mockImplementation(async path => response(path==='/timeline/experiences/trip' ? item :
    {items:path==='/timeline/experiences' ? [item] : [],next_cursor:null}));
  const router = createMemoryRouter([
    {path:'/timeline/experiences/:id',element:<ExperienceDetailPage/>},
    {path:'/timeline/experiences',element:<ExperiencesPage/>},
  ],{initialEntries:['/timeline/experiences/trip']});
  render(<RouterProvider router={router}/>);
  const hero = await screen.findByTestId('experience-cover-hero');
  await toggle();
  await waitFor(() => expect(hero.querySelector('img')).toHaveAttribute('src',expect.stringContaining('photo1.')));
  expect(screen.getAllByRole('button',{name:/Enlarge photo/})).toHaveLength(2);
  expect(issued()).not.toContain('thumbnail://640/'+photo.asset_ref);
  await act(async () => router.navigate('/timeline/experiences'));
  await waitFor(() => expect(document.querySelector('main a img')).toHaveAttribute('src',expect.stringContaining('photo1.')));
});
