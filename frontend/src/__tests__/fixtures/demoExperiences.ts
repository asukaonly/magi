import first from '../../../../demo-content/cheng/days/01.json';
import second from '../../../../demo-content/cheng/days/02.json';
import third from '../../../../demo-content/cheng/days/03.json';
import albums from '../../../../demo-content/cheng/experiences.json';

const days = new Map([...first, ...second, ...third].flatMap(day =>
  day.records.map(record => [record.id, day.date] as const)));

export const experiences = {
  suggestions: albums.suggestions,
  saved: albums.saved.map(album => ({
    ...album,
    chapters: album.chapters.map(chapter => {
      const dates = chapter.refs.map(key => days.get(key)).sort();
      return { ...chapter, start: dates[0], end: dates.at(-1) };
    }),
  })),
};
