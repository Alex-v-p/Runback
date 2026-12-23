import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-sign-in-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Sign in" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SignIn {}
