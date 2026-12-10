import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { FormPanel } from './FormPanel';
import { fieldBox } from './PdfViewer';
import type { PdfField } from '@/api/docHooks';

const f = (over: Partial<PdfField>): PdfField => ({ name: 'x', type: 'text', value: null, required: false, readonly: false, fillable: true, page: 0, rects: [], ...over });

describe('fieldBox', () => {
  it('flips PDF points (origin bottom-left) into CSS pixels at the render scale', () => {
    expect(fieldBox([72, 690, 272, 710], 792, 1.5)).toEqual({ left: 108, top: 123, width: 300, height: 30 });
    expect(fieldBox([0, 0, 10, 10], 100, 2)).toEqual({ left: 0, top: 180, width: 20, height: 20 });
  });
});

describe('FormPanel', () => {
  const fields: PdfField[] = [
    f({ name: 'student_name', required: true }),
    f({ name: 'permission', type: 'checkbox', required: true }),
    f({ name: 'transport', type: 'radio', options: [{ value: 'bus', label: 'bus' }, { value: 'car', label: 'car' }] }),
    f({ name: 'grade', type: 'dropdown', options: [{ value: '3', label: 'Grade 3' }, { value: '4', label: 'Grade 4' }] }),
    f({ name: 'signature', type: 'signature', fillable: false }),
  ];

  it('blocks submit until required fields are answered and lists what is missing', async () => {
    const onSubmit = vi.fn();
    render(<FormPanel fields={fields} submitLabel="Fill a copy" onSubmit={onSubmit} />);
    expect(screen.getByRole('button', { name: 'Fill a copy' })).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent('student_name');
    await userEvent.type(screen.getByLabelText(/student_name/), 'Ada');
    expect(screen.getByRole('button', { name: 'Fill a copy' })).toBeEnabled();
  });

  it('submits typed values for text, checkbox, radio and dropdown; unfillable fields are only mentioned', async () => {
    const onSubmit = vi.fn();
    render(<FormPanel fields={fields} submitLabel="Fill a copy" onSubmit={onSubmit} />);
    await userEvent.type(screen.getByLabelText(/student_name/), 'Ada');
    await userEvent.click(screen.getByLabelText(/permission/));
    await userEvent.click(screen.getByLabelText('bus'));
    await userEvent.selectOptions(screen.getByLabelText('grade'), 'Grade 4');
    await userEvent.click(screen.getByRole('button', { name: 'Fill a copy' }));
    expect(onSubmit).toHaveBeenCalledWith({ student_name: 'Ada', permission: true, transport: 'bus', grade: 'Grade 4' });
    expect(screen.getByText(/cannot be filled automatically: signature/)).toBeInTheDocument();
  });
});
