import { ChangeDetectionStrategy, Component } from '@angular/core';

import { UnbuiltPage } from '../../shared/ui/unbuilt-page';

@Component({
  selector: 'app-password-reset-page',
  imports: [UnbuiltPage],
  template: '<app-unbuilt-page heading="Password reset" />',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PasswordReset {}
