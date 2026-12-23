import { TestBed } from '@angular/core/testing';

import { Choices } from './choices';

describe('Choices', () => {
  it('brings the chosen one into view without scrolling the page', async () => {
    const scroll = vi.fn();
    const original = Element.prototype.scrollIntoView;

    Element.prototype.scrollIntoView = scroll;

    const fixture = TestBed.createComponent(Choices);

    fixture.componentRef.setInput('label', 'View');
    fixture.componentRef.setInput('choices', [{ value: 'list', label: 'List' }]);
    fixture.componentRef.setInput('value', 'list');
    await fixture.whenStable();
    Element.prototype.scrollIntoView = original;

    expect(scroll).not.toHaveBeenCalled();
  });
});
