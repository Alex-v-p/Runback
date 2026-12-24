import {
  ChangeDetectionStrategy,
  Component,
  Directive,
  OnInit,
  ViewContainerRef,
  inject,
  input,
  inputBinding,
  outputBinding,
} from '@angular/core';

import { OpenDialog, SharedDialogStack } from './shared-dialog';

/** Creates the component of one open dialog; it goes when this does. */
@Directive({ selector: '[appSharedDialogPart]' })
export class SharedDialogPart implements OnInit {
  readonly dialog = input.required<OpenDialog>({ alias: 'appSharedDialogPart' });

  private readonly view = inject(ViewContainerRef);

  private readonly stack = inject(SharedDialogStack);

  ngOnInit(): void {
    const dialog = this.dialog();

    this.view.createComponent(dialog.part, {
      bindings: [
        inputBinding('request', () => dialog.request),
        outputBinding('answered', (result) => this.stack.answer(dialog, result)),
      ],
    });
  }
}

/** Draws the open shared dialogs; a later one lies over the earlier. */
@Component({
  selector: 'app-shared-dialog-outlet',
  imports: [SharedDialogPart],
  template: `
    @for (dialog of stack.open(); track dialog) {
      <ng-container [appSharedDialogPart]="dialog" />
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SharedDialogOutlet {
  protected readonly stack = inject(SharedDialogStack);
}
