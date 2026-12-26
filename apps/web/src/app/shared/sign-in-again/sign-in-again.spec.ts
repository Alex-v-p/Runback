import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { DeferBlockBehavior, DeferBlockState, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { SessionState } from '../../core/session/session-state';
import { SignInAgain } from './sign-in-again';

describe('SignInAgain', () => {
  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting()],
      deferBlockBehavior: DeferBlockBehavior.Manual,
    });
  });

  it('says that the sign-in ended when the code of its dialog does not load', async () => {
    TestBed.inject(SessionState).markSignedIn();
    TestBed.inject(SessionState).markSignedOut();

    const fixture = TestBed.createComponent(SignInAgain);
    const [block] = await fixture.getDeferBlocks();

    await block.render(DeferBlockState.Error);

    const element = fixture.nativeElement as HTMLElement;

    expect(element.textContent).toContain('You were signed out.');
    expect(element.querySelector('button[appButton="primary"]')).not.toBeNull();
  });
});
