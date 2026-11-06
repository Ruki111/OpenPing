// Choices for scheduling a campaign, as plain dropdown options in the user's local time.

export type ScheduleOption = { value: string; label: string };

const STEP_MINUTES = 15;
// The API refuses a time that has passed, so leave room to finish the form and confirm.
const LEAD_MS = 5 * 60 * 1000;
// ponytail: 90 days of dropdown, add a calendar if people schedule further ahead.
const DAYS_AHEAD = 90;
/** Meta deletes uploaded files after 30 days; matches MEDIA_SCHEDULE_DAYS in the API. */
export const MEDIA_DAYS_AHEAD = 28;

/** The API counts exact time from now, not calendar days, so the last day only runs until this moment. */
export const mediaScheduleLimit = (now: Date) => new Date(now.getTime() + MEDIA_DAYS_AHEAD * 24 * 60 * 60 * 1000);

const pad = (n: number) => String(n).padStart(2, "0");

/** The slots left on `day` ("YYYY-MM-DD") up to `limit`, soonest first; empty once the day is over. */
export function timeOptions(day: string, now: Date, limit?: Date): ScheduleOption[] {
  const [year, month, date] = day.split("-").map(Number);
  const earliest = now.getTime() + LEAD_MS;
  const options: ScheduleOption[] = [];
  for (let minutes = 0; minutes < 24 * 60; minutes += STEP_MINUTES) {
    const hour = Math.floor(minutes / 60);
    const minute = minutes % 60;
    const slot = new Date(year, month - 1, date, hour, minute);
    if (slot.getTime() >= earliest && (!limit || slot <= limit)) {
      options.push({
        value: `${pad(hour)}:${pad(minute)}`,
        label: slot.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }),
      });
    }
  }
  return options;
}

/** Today (while it still has a slot), Tomorrow, then dated days. */
export function dayOptions(now: Date, limit?: Date): ScheduleOption[] {
  const options: ScheduleOption[] = [];
  const daysAhead = limit ? MEDIA_DAYS_AHEAD : DAYS_AHEAD;
  for (let offset = 0; offset <= daysAhead; offset++) {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset);
    const value = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    if ((offset === 0 || offset === daysAhead) && !timeOptions(value, now, limit).length) continue;
    const label = offset === 0 ? "Today" : offset === 1 ? "Tomorrow" : d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
    options.push({ value, label });
  }
  return options;
}
