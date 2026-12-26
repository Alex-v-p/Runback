/** "Brussels time": the city of the server's time zone. A zone without a city reads by its name. */
export function timeZoneWords(timeZone: string): string {
  const [area, ...rest] = timeZone.split('/');
  const city = rest.at(-1);

  if (city === undefined || area === 'Etc') {
    return city ?? area;
  }

  return `${city.replaceAll('_', ' ')} time`;
}
