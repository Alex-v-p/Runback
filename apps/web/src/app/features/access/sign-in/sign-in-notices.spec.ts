import { signInNotice } from './sign-in-notices';

describe('signInNotice', () => {
  const status = {
    setup_required: false,
    setup_code: null,
    setup_finished: true,
    demo: false,
    secure_cookies: false,
    session_idle_days: 7,
    session_max_days: 90,
    sign_in_pause_seconds: null,
    signed_out_because: null,
  };

  it('says nothing to a browser that had no sign-in', () => {
    expect(signInNotice(null, status, false)).toBeNull();
  });

  it('gives the server’s number of days', () => {
    const notice = signInNotice(null, { ...status, signed_out_because: 'not_used' }, true);

    expect(notice?.title).toContain('7 days');
  });

  it('knows of a sign-in the server has forgotten only from the browser', () => {
    expect(signInNotice(null, status, true)).not.toBeNull();
  });

  it('puts what the page before knows above what the server says', () => {
    const notice = signInNotice(
      'passwordChanged',
      { ...status, signed_out_because: 'password_changed' },
      true,
    );

    expect(notice?.tone).toBe('ok');
  });
});
