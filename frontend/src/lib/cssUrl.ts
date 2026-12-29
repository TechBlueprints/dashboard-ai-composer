/** A picture's address as a style takes it. Between plain quotes, one with an apostrophe in it ends there,
 *  and there is no picture. */
export function cssUrl(address: string): string {
  return `url(${JSON.stringify(address)})`;
}
