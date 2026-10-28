import { useEffect, useMemo, useState, type CSSProperties } from 'react';
import { ArrowUpRight, CalendarClock, ChevronLeft, ChevronRight, CircleAlert, Clock3, LoaderCircle, RefreshCw, Video } from 'lucide-react';
import { Link } from 'react-router-dom';

import { getApiError, listMeetings } from '@/meeting/Meetingapi';
import type { Meeting } from '@/meeting/types';
import './calendar.css';

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const PAGE_SIZE = 100;

function monthStart(date: Date, offset = 0) {
  return new Date(date.getFullYear(), date.getMonth() + offset, 1);
}

function dayKey(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

function formatTime(value: string) {
  return new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' }).format(new Date(value));
}

function formatDate(value: string | Date) {
  return new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric' }).format(typeof value === 'string' ? new Date(value) : value);
}

function sourceLabel(meeting: Meeting) {
  return meeting.calendar_synced ? 'Teams calendar' : 'Sent by invite';
}

export default function CalendarPage() {
  const [viewMonth, setViewMonth] = useState(() => monthStart(new Date()));
  const [selectedDay, setSelectedDay] = useState(() => dayKey(new Date()));
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [nextMeeting, setNextMeeting] = useState<Meeting | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);

  useEffect(() => {
    let active = true;
    let inFlight = false;
    const controller = new AbortController();
    setMeetings([]);
    setLastUpdated(null);
    const load = async (showLoading: boolean) => {
      if (inFlight) return;
      inFlight = true;
      if (showLoading) setLoading(true);
      try {
        const now = new Date();
        const start = monthStart(viewMonth);
        const end = monthStart(viewMonth, 1);
        const joinFrom = new Date(Math.max(start.getTime(), now.getTime())).toISOString();
        const upcoming = await listMeetings({
          status: 'scheduled', join_from: now.toISOString(), sort_by: 'join_at',
          sort_order: 'oldest', limit: 1, offset: 0,
        }, controller.signal);
        const monthMeetings: Meeting[] = [];
        if (start < end && new Date(joinFrom) < end) {
          let offset = 0;
          let total = 0;
          do {
            const page = await listMeetings({
              status: 'scheduled', join_from: joinFrom, join_until: end.toISOString(),
              sort_by: 'join_at', sort_order: 'oldest', limit: PAGE_SIZE, offset,
            }, controller.signal);
            monthMeetings.push(...page.data);
            offset += page.data.length;
            total = page.total;
          } while (offset < total && monthMeetings.length < total);
        }
        if (active) {
          setMeetings(monthMeetings);
          setNextMeeting(upcoming.data[0] ?? null);
          setLastUpdated(new Date());
          setError('');
        }
      } catch (requestError) {
        if (active) setError(getApiError(requestError));
      } finally {
        inFlight = false;
        if (active) setLoading(false);
      }
    };
    void load(true);
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load(false);
    }, 30000);
    return () => { active = false; controller.abort(); window.clearInterval(timer); };
  }, [viewMonth, refreshToken]);

  const eventsByDay = useMemo(() => {
    const grouped = new Map<string, Meeting[]>();
    for (const meeting of meetings) {
      if (!meeting.join_at) continue;
      const key = dayKey(new Date(meeting.join_at));
      grouped.set(key, [...(grouped.get(key) ?? []), meeting]);
    }
    return grouped;
  }, [meetings]);

  const days = useMemo(() => {
    const first = monthStart(viewMonth);
    const mondayOffset = (first.getDay() + 6) % 7;
    const count = Math.ceil((mondayOffset + new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate()) / 7) * 7;
    return Array.from({ length: count }, (_, index) => new Date(first.getFullYear(), first.getMonth(), index - mondayOffset + 1));
  }, [viewMonth]);

  const today = dayKey(new Date());
  const selectedMeetings = eventsByDay.get(selectedDay) ?? [];
  const canGoBack = viewMonth.getTime() > monthStart(new Date()).getTime();
  const monthLabel = new Intl.DateTimeFormat(undefined, { month: 'long', year: 'numeric' }).format(viewMonth);
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;

  function changeMonth(offset: number) {
    const next = monthStart(viewMonth, offset);
    setViewMonth(next);
    setSelectedDay(dayKey(next.getTime() === monthStart(new Date()).getTime() ? new Date() : next));
  }

  function goToday() {
    setViewMonth(monthStart(new Date()));
    setSelectedDay(dayKey(new Date()));
  }

  return (
    <main id="main" className="calendar-page fade-in">
      <div className="calendar-top">
        <div>
          <h1>Calendar</h1>
          <p>Upcoming bot joins from the Teams calendar. Times in {timezone}.</p>
        </div>
        <button type="button" className="icon-btn" onClick={() => setRefreshToken((value) => value + 1)} disabled={loading} aria-label="Refresh calendar" title={lastUpdated ? `Updated ${lastUpdated.toLocaleTimeString()}` : 'Refresh'}><RefreshCw size={15} className={loading ? 'spin' : ''} /></button>
      </div>

      <section className="next-card" aria-live="polite" aria-label="Next bot join">
        <span className="next-label"><span className="dot scheduled" /> Next bot join</span>
        {loading && !lastUpdated ? <p className="muted"><LoaderCircle size={14} className="spin" /> Finding the next meeting</p>
          : error && !lastUpdated ? <p className="muted">Schedule unavailable, try refreshing.</p>
          : nextMeeting?.join_at ? (
            <Link className="next-body" to={`/meetings/${nextMeeting.meeting_id}`}>
              <span className="next-date"><strong>{new Date(nextMeeting.join_at).getDate()}</strong><small>{new Intl.DateTimeFormat(undefined, { month: 'short' }).format(new Date(nextMeeting.join_at))}</small></span>
              <span className="next-text"><strong>{nextMeeting.title}</strong><small><Clock3 size={13} /> {formatDate(nextMeeting.join_at)} · {formatTime(nextMeeting.join_at)}{nextMeeting.ends_at ? ` – ${formatTime(nextMeeting.ends_at)}` : ''}</small></span>
              <ArrowUpRight size={16} className="next-arrow" />
            </Link>
          ) : <p className="muted">No upcoming bot joins yet.</p>}
      </section>

      {error && <div className="alert alert-error" role="alert"><CircleAlert size={16} /><span>{error}</span></div>}

      <div className="calendar-layout">
        <section className="month" aria-label="Bot calendar">
          <div className="month-top">
            <h2>{monthLabel}</h2>
            <div className="month-controls">
              <button type="button" className="btn" onClick={goToday}>Today</button>
              <button type="button" className="icon-btn" onClick={() => changeMonth(-1)} disabled={!canGoBack} aria-label="Previous month"><ChevronLeft size={17} /></button>
              <button type="button" className="icon-btn" onClick={() => changeMonth(1)} aria-label="Next month"><ChevronRight size={17} /></button>
            </div>
          </div>
          <div className="month-weekdays" aria-hidden="true">{WEEKDAYS.map((day) => <span key={day}>{day}</span>)}</div>
          <div className="month-grid" key={monthLabel}>{days.map((date) => {
            const key = dayKey(date);
            const items = eventsByDay.get(key) ?? [];
            const outside = date.getMonth() !== viewMonth.getMonth();
            const past = key < today;
            return <button type="button" key={key} className={`day${outside ? ' outside' : ''}${past ? ' past' : ''}${key === today ? ' today' : ''}${key === selectedDay ? ' selected' : ''}`} onClick={() => { if (outside) setViewMonth(monthStart(date)); setSelectedDay(key); }} disabled={past} aria-pressed={key === selectedDay} aria-label={`${formatDate(date)}${items.length ? `, ${items.length} scheduled bot${items.length === 1 ? '' : 's'}` : ', no scheduled bots'}`}>
              <span className="day-number">{date.getDate()}</span>
              {items.length > 0 && <span className="day-events"><span className="day-event-title">{items[0].title}</span>{items.length > 1 && <small>+{items.length - 1}</small>}</span>}
            </button>;
          })}</div>
          <div className="month-foot"><span><span className="dot scheduled" /> Bot booked</span><span>{meetings.length} this month</span></div>
        </section>

        <section className="agenda" aria-label="Selected day">
          <div className="agenda-top">
            <h2>{new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric' }).format(new Date(`${selectedDay}T12:00:00`))}</h2>
            <span className="count">{selectedMeetings.length} bot join{selectedMeetings.length === 1 ? '' : 's'}</span>
          </div>
          {loading ? <p className="muted agenda-empty"><LoaderCircle size={14} className="spin" /> Loading this day</p>
            : selectedMeetings.length ? (
              <ul className="agenda-list" key={selectedDay}>{selectedMeetings.map((meeting, index) => (
                <li key={meeting.meeting_id} style={{ '--i': index } as CSSProperties}>
                  <Link className="agenda-item" to={`/meetings/${meeting.meeting_id}`}>
                    <span className="agenda-time"><strong>{meeting.join_at ? formatTime(meeting.join_at) : '—'}</strong>{meeting.ends_at && <small>{formatTime(meeting.ends_at)}</small>}</span>
                    <span className="agenda-text"><strong>{meeting.title}</strong><small><Video size={12} /> {sourceLabel(meeting)} · {meeting.recipient_email ? `Minutes to ${meeting.recipient_email}` : 'Minutes to the notetaker mailbox'}</small></span>
                    <ArrowUpRight size={15} className="agenda-arrow" />
                  </Link>
                </li>
              ))}</ul>
            ) : <div className="panel-empty agenda-empty"><span className="panel-empty-icon"><CalendarClock size={20} /></span><h3>Nothing booked</h3><p>Invite the notetaker to a Teams meeting and its join time shows up here.</p></div>}
        </section>
      </div>
    </main>
  );
}
