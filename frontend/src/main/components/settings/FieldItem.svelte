<script lang="ts">
  import { Eye, EyeOff } from 'lucide-svelte';
  import FieldItem from './FieldItem.svelte';
  import SelectField from './SelectField.svelte';
  import SpeechDataNotice from '../../../common/components/SpeechDataNotice.svelte';
  import type { FieldValue, PrimitiveValue, SettingField } from './types';

  interface Props {
    field: SettingField;
    sectionId: string;
    path?: string[];
    variant?: 'card' | 'flat';
    disabled?: boolean;
    showBooleanOff?: boolean;
    booleanLabels?: { on: string; off: string };
    updateField: (field: SettingField, value: FieldValue) => void;
    updateGroupField: (group: SettingField, child: SettingField, value: FieldValue) => void;
    parentGroup?: SettingField | null;
    onCalibrateAudio?: (field: SettingField, parentGroup: SettingField | null) => Promise<void>;
    onTestSpeech?: () => void;
  }

  let {
    field,
    sectionId,
    path = [],
    variant = 'card',
    disabled = false,
    showBooleanOff = false,
    booleanLabels = { on: 'オン', off: 'オフ' },
    updateField,
    updateGroupField,
    parentGroup = null,
    onCalibrateAudio,
    onTestSpeech,
  }: Props = $props();

  const checked = $derived(!showBooleanOff && Boolean(field.value));
  const pathTokens = $derived([...path, field.id]);
  const elementId = $derived(`${sectionId}-${pathTokens.join('-')}`);
  const labelElementId = $derived(`${elementId}-label`);
  const descriptionId = $derived(`${elementId}-description`);

  let showPassword = $state(false);
  let listText = $state('');
  let calibrateMessage = $state('');
  let calibrateIsError = $state(false);
  let isCalibrating = $state(false);

  async function runCalibrate(): Promise<void> {
    if (!onCalibrateAudio) {
      return;
    }
    isCalibrating = true;
    calibrateMessage = '実行中です。10秒間何も喋らず、環境音のみを測定してください...';
    calibrateIsError = false;
    try {
      await onCalibrateAudio(field, parentGroup ?? null);
      calibrateMessage = '自動調整が完了しました。';
    } catch (error) {
      calibrateMessage = error instanceof Error ? error.message : '自動調整に失敗しました。';
      calibrateIsError = true;
    } finally {
      isCalibrating = false;
    }
  }

  // field.value のみに依存するように最適化（field全体への依存を回避）
  $effect(() => {
    if (field.type === 'list' && Array.isArray(field.value)) {
      const newListText = field.value.join('\n');
      if (newListText !== listText) {
        listText = newListText;
      }
    }
  });

  function commitPrimitive(value: PrimitiveValue): void {
    if (parentGroup) {
      updateGroupField(parentGroup, field, value);
    } else {
      updateField(field, value);
    }
  }

  function commitInteger(event: Event): void {
    const target = event.currentTarget as HTMLInputElement;
    const parsed = Number.parseInt(target.value, 10);
    commitPrimitive(Number.isNaN(parsed) ? 0 : parsed);
  }

  function commitFloat(event: Event): void {
    const target = event.currentTarget as HTMLInputElement;
    const parsed = Number.parseFloat(target.value);
    commitPrimitive(Number.isNaN(parsed) ? 0 : parsed);
  }

  function commitList(event: Event): void {
    const target = event.currentTarget as HTMLTextAreaElement;
    const items = target.value
      .split(/\r?\n/)
      .map((item) => item.trim())
      .filter((item) => item.length > 0);
    listText = items.join('\n');
    commitPrimitive(items);
  }

  function commitText(event: Event): void {
    const target = event.currentTarget as HTMLInputElement | HTMLTextAreaElement;
    commitPrimitive(target.value);
  }

  function commitCheckbox(event: Event): void {
    const target = event.currentTarget as HTMLInputElement;
    commitPrimitive(target.checked);
  }

  function commitSelectValue(option: string): void {
    commitPrimitive(option);
  }

  function shouldUseTextarea(value: unknown): boolean {
    return typeof value === 'string' && (value.includes('\n') || value.length > 80);
  }

  function stringValue(current: FieldValue | null | undefined): string {
    if (typeof current === 'string') {
      return current;
    }
    return '';
  }
</script>

{#if field.type === 'group' && field.children}
  <div
    class="field-group"
    role="group"
    aria-labelledby={labelElementId}
    data-testid={`settings-field-${sectionId}-${pathTokens.join('-')}`}
  >
    <h3
      id={labelElementId}
      class="field-group-heading"
      class:required={field.requirement === 'required'}
    >
      <span>{field.label}</span>
      {#if field.requirement === 'required'}
        <span class="requirement-badge">必須</span>
      {:else if field.requirement === 'conditional'}
        <span class="requirement-badge">{field.requirement_note ?? '条件付き必須'}</span>
      {/if}
    </h3>
    {#if field.description}
      <p class="field-description">{field.description}</p>
    {/if}
    <div class="field-group-children">
      {#each field.children as child (child.id)}
        <FieldItem
          field={child}
          {sectionId}
          path={[...pathTokens]}
          {updateField}
          {updateGroupField}
          parentGroup={field}
          {onCalibrateAudio}
          {onTestSpeech}
        />
      {/each}
    </div>
    {#if field.id === 'speech_transcriber'}
      <SpeechDataNotice />
    {/if}
    {#if field.id === 'speech_transcriber' && onTestSpeech}
      <button
        type="button"
        class="speech-test-button"
        data-testid="speech-test-open-button"
        onclick={onTestSpeech}
      >
        音声認識をテスト
      </button>
    {/if}
  </div>
{:else}
  <div
    class="field-item"
    class:boolean-field={field.type === 'boolean'}
    class:group-child={parentGroup !== null}
    class:flat-field={variant === 'flat'}
    data-type={field.type}
    data-testid={`settings-field-${sectionId}-${pathTokens.join('-')}`}
  >
    <div class="field-header">
      <label id={labelElementId} for={elementId} class:required={field.requirement === 'required'}>
        <span>{field.label}</span>
        {#if field.requirement === 'required'}
          <span class="requirement-badge">必須</span>
        {:else if field.requirement === 'conditional'}
          <span class="requirement-badge">{field.requirement_note ?? '条件付き必須'}</span>
        {/if}
      </label>
      {#if field.description}
        <p id={descriptionId} class="field-description">{field.description}</p>
      {/if}
    </div>
    {#if field.type === 'boolean'}
      <div class="boolean-control">
        <span class="toggle-state" aria-hidden="true"
          >{checked ? booleanLabels.on : booleanLabels.off}</span
        >
        <label class="toggle-switch" for={elementId}>
          <input
            id={elementId}
            aria-describedby={field.description ? descriptionId : undefined}
            type="checkbox"
            {checked}
            {disabled}
            onchange={commitCheckbox}
          />
          <span class="toggle-slider"></span>
        </label>
      </div>
    {:else if field.type === 'integer'}
      <div class="integer-field-container">
        <input
          id={elementId}
          aria-describedby={field.description ? descriptionId : undefined}
          type="number"
          step="1"
          value={typeof field.value === 'number' ? field.value : ''}
          oninput={commitInteger}
        />
        {#if field.id === 'energy_threshold' && onCalibrateAudio}
          <button
            type="button"
            class="calibrate-button"
            disabled={isCalibrating}
            onclick={runCalibrate}
          >
            {isCalibrating ? '調整中...' : '自動調整を実行'}
          </button>
        {/if}
      </div>
      {#if field.id === 'energy_threshold' && calibrateMessage}
        <p class="calibrate-message" class:error={calibrateIsError}>{calibrateMessage}</p>
      {/if}
    {:else if field.type === 'float'}
      <input
        id={elementId}
        aria-describedby={field.description ? descriptionId : undefined}
        type="number"
        step="any"
        value={typeof field.value === 'number' ? field.value : ''}
        oninput={commitFloat}
      />
    {:else if field.type === 'select'}
      <SelectField
        id={elementId}
        labelId={field.label ? labelElementId : undefined}
        descriptionId={field.description ? descriptionId : undefined}
        options={field.choices ?? []}
        optionLabels={field.choice_labels ?? {}}
        value={typeof field.value === 'string' ? field.value : ''}
        placeholder="選択してください"
        onChange={(v) => commitSelectValue(v)}
      />
    {:else if field.type === 'list'}
      <textarea
        id={elementId}
        aria-describedby={field.description ? descriptionId : undefined}
        class="list-input"
        rows="6"
        value={listText}
        oninput={commitList}
      ></textarea>
    {:else if field.type === 'password'}
      <div class="password-field">
        <input
          id={elementId}
          aria-describedby={field.description ? descriptionId : undefined}
          type={showPassword ? 'text' : 'password'}
          value={stringValue(field.value)}
          oninput={commitText}
          autocomplete="current-password"
        />
        <button
          type="button"
          class="password-toggle"
          onclick={() => (showPassword = !showPassword)}
          aria-label={showPassword ? 'パスワードを隠す' : 'パスワードを表示'}
        >
          {#if showPassword}
            <EyeOff size={18} />
          {:else}
            <Eye size={18} />
          {/if}
        </button>
      </div>
    {:else if shouldUseTextarea(field.value)}
      <textarea
        id={elementId}
        aria-describedby={field.description ? descriptionId : undefined}
        rows="4"
        value={stringValue(field.value)}
        oninput={commitText}
      ></textarea>
    {:else}
      <input
        id={elementId}
        aria-describedby={field.description ? descriptionId : undefined}
        type="text"
        value={stringValue(field.value)}
        oninput={commitText}
      />
    {/if}
  </div>
{/if}

<style>
  .field-item {
    display: flex;
    flex-direction: column;
    gap: 0.9rem;
    padding: 1.25rem;
    border-radius: 0.875rem;
    background: linear-gradient(
      135deg,
      rgba(var(--theme-rgb-surface-card), 0.72) 0%,
      rgba(var(--theme-rgb-surface-card-dark), 0.62) 100%
    );
    border: 1px solid rgba(var(--theme-rgb-white), 0.1);
    box-shadow:
      0 0.35rem 1rem rgba(var(--theme-rgb-black), 0.16),
      inset 0 1px 0 rgba(var(--theme-rgb-white), 0.08);
    transition:
      border-color 0.25s ease,
      box-shadow 0.25s ease;
    width: 100%;
    text-align: left;
  }

  .field-item:hover {
    border-color: rgba(var(--theme-rgb-accent), 0.2);
    box-shadow:
      0 0.45rem 1.2rem rgba(var(--theme-rgb-accent), 0.1),
      inset 0 1px 0 rgba(var(--theme-rgb-white), 0.12);
  }

  .field-item.group-child,
  .field-item.group-child:hover,
  .field-item.flat-field,
  .field-item.flat-field:hover {
    padding: 1rem 0;
    border: 0;
    border-bottom: 1px solid rgba(var(--theme-rgb-white), 0.1);
    border-radius: 0;
    background: transparent;
    box-shadow: none;
  }

  .field-item.boolean-field {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    column-gap: 1.5rem;
  }

  .field-header {
    display: flex;
    flex-direction: column;
    gap: 0.35rem;
    width: 100%;
  }

  label {
    display: inline-flex;
    align-items: center;
    gap: 0.55rem;
    flex-wrap: wrap;
    font-weight: 600;
    color: rgba(var(--theme-rgb-light-bg-alt), 0.92);
  }

  label.required {
    color: rgba(var(--theme-rgb-light-bg-alt), 0.92);
  }

  .requirement-badge {
    display: inline-flex;
    align-items: center;
    min-height: 1.35rem;
    padding: 0.1rem 0.45rem;
    border: 1px solid rgba(var(--theme-rgb-accent), 0.38);
    border-radius: 999px;
    background: rgba(var(--theme-rgb-accent), 0.12);
    color: var(--accent-color);
    font-size: 0.72rem;
    font-weight: 700;
    line-height: 1;
    letter-spacing: 0.04em;
  }

  input[type='text'],
  input[type='password'],
  input[type='number'],
  textarea {
    width: 100%;
    background: rgba(var(--theme-rgb-black), 0.2);
    border: 1px solid rgba(var(--theme-rgb-white), 0.16);
    border-radius: 0.625rem;
    padding: 0.75rem 1rem;
    color: rgba(var(--theme-rgb-light-slate), 0.95);
    font-size: 0.95rem;
    box-shadow:
      inset 0 1px 2px rgba(var(--theme-rgb-black), 0.32),
      0 1px 2px rgba(var(--theme-rgb-black), 0.16);
    transition:
      border-color 0.2s ease,
      box-shadow 0.2s ease,
      background 0.2s ease;
  }

  input[type='text']:focus,
  input[type='password']:focus,
  input[type='number']:focus,
  textarea:focus {
    outline: none;
    border-color: rgba(var(--theme-rgb-accent), 0.55);
    background: linear-gradient(
      135deg,
      rgba(var(--theme-rgb-accent), 0.12) 0%,
      rgba(var(--theme-rgb-accent), 0.05) 100%
    );
    box-shadow:
      0 0 0 0.1875rem rgba(var(--theme-rgb-accent), 0.14),
      0 0.25rem 0.7rem rgba(var(--theme-rgb-accent), 0.16),
      inset 0 0 0.5rem rgba(var(--theme-rgb-accent), 0.3);
  }

  input::placeholder,
  textarea::placeholder {
    color: rgba(var(--theme-rgb-slate), 0.6);
  }

  input[type='checkbox'] {
    position: absolute;
    opacity: 0;
    width: 0;
    height: 0;
  }

  .toggle-switch {
    position: relative;
    display: inline-block;
    width: 3.5rem;
    height: 2rem;
    cursor: pointer;
  }

  .boolean-control {
    display: inline-flex;
    align-items: center;
    justify-content: flex-end;
    gap: 0.7rem;
  }

  .toggle-state {
    min-width: 2rem;
    color: rgba(var(--theme-rgb-light-slate), 0.78);
    font-size: 0.82rem;
    font-weight: 600;
    text-align: right;
  }

  .toggle-slider {
    position: absolute;
    inset: 0;
    background: linear-gradient(
      135deg,
      rgba(var(--theme-rgb-slate), 0.28) 0%,
      rgba(var(--theme-rgb-slate-500), 0.28) 100%
    );
    border: 1px solid rgba(var(--theme-rgb-slate), 0.45);
    border-radius: 2rem;
    transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
    box-shadow:
      inset 0 0.125rem 0.25rem rgba(var(--theme-rgb-black), 0.25),
      0 0.125rem 0.25rem rgba(var(--theme-rgb-black), 0.15);
  }

  .toggle-slider::before {
    content: '';
    position: absolute;
    height: 1.5rem;
    width: 1.5rem;
    left: 0.25rem;
    bottom: 0.25rem;
    background: linear-gradient(
      135deg,
      rgba(var(--theme-rgb-white), 0.95) 0%,
      rgba(var(--theme-rgb-light-slate), 0.9) 100%
    );
    border-radius: 50%;
    transition: inherit;
    box-shadow:
      0 0.25rem 0.5rem rgba(var(--theme-rgb-black), 0.35),
      0 0.125rem 0.25rem rgba(var(--theme-rgb-black), 0.25);
  }

  input[type='checkbox']:checked + .toggle-slider {
    background: linear-gradient(
      135deg,
      rgba(var(--theme-rgb-accent), 0.92) 0%,
      rgba(var(--theme-rgb-accent), 0.78) 100%
    );
    border-color: rgba(var(--theme-rgb-accent), 0.65);
    box-shadow:
      inset 0 0.125rem 0.35rem rgba(var(--theme-rgb-black), 0.15),
      0 0.3rem 0.7rem rgba(var(--theme-rgb-accent), 0.2);
  }

  input[type='checkbox']:checked + .toggle-slider::before {
    transform: translateX(1.5rem);
    background: linear-gradient(
      135deg,
      rgba(var(--theme-rgb-white), 1) 0%,
      rgba(var(--theme-rgb-light-green-bg), 0.96) 100%
    );
    box-shadow:
      0 0.3rem 0.6rem rgba(var(--theme-rgb-black), 0.28),
      0 0.125rem 0.35rem rgba(var(--theme-rgb-accent), 0.24);
  }

  input[type='checkbox']:focus + .toggle-slider {
    outline: 0.125rem solid rgba(var(--theme-rgb-accent), 0.55);
    outline-offset: 0.125rem;
  }

  .toggle-switch:hover .toggle-slider {
    border-color: rgba(var(--theme-rgb-accent), 0.5);
    box-shadow:
      inset 0 0.125rem 0.35rem rgba(var(--theme-rgb-black), 0.22),
      0 0.2rem 0.55rem rgba(var(--theme-rgb-accent), 0.18);
  }

  input[type='checkbox']:checked + .toggle-slider:hover {
    background: linear-gradient(
      135deg,
      rgba(var(--theme-rgb-accent), 1) 0%,
      rgba(var(--theme-rgb-accent), 0.86) 100%
    );
    box-shadow:
      inset 0 0.125rem 0.35rem rgba(var(--theme-rgb-black), 0.18),
      0 0.28rem 0.8rem rgba(var(--theme-rgb-accent), 0.26);
  }

  textarea {
    resize: vertical;
    min-height: 3.5rem;
  }

  .list-input {
    min-height: 6rem;
  }

  .field-description {
    font-size: 0.85rem;
    color: rgba(var(--theme-rgb-light-slate), 0.68);
    margin: 0;
  }

  .field-group {
    border: 1px solid rgba(var(--theme-rgb-white), 0.12);
    border-radius: 1rem;
    padding: 1.25rem;
    margin: 0;
    background: linear-gradient(
      135deg,
      rgba(var(--theme-rgb-surface-card), 0.76) 0%,
      rgba(var(--theme-rgb-surface-card-dark), 0.68) 100%
    );
    box-shadow:
      0 0.35rem 1rem rgba(var(--theme-rgb-black), 0.16),
      inset 0 1px 0 rgba(var(--theme-rgb-white), 0.08);
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }

  .field-group-heading {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    width: 100%;
    box-sizing: border-box;
    margin: 0;
    padding: 0 0 0.5rem;
    font-size: 1rem;
    font-weight: 600;
    color: rgba(var(--theme-rgb-light-bg-alt), 0.94);
    text-align: left;
  }

  .field-group-heading.required {
    color: rgba(var(--theme-rgb-light-bg-alt), 0.94);
  }

  .field-group-children {
    display: flex;
    flex-direction: column;
    gap: 0;
  }

  .field-group .field-description {
    margin-top: 0;
  }

  .integer-field-container {
    display: flex;
    gap: 0.75rem;
    align-items: center;
    width: 100%;
  }

  .calibrate-button {
    background: rgba(var(--theme-rgb-white), 0.08);
    border: 1px solid rgba(var(--theme-rgb-white), 0.2);
    color: var(--theme-text-primary);
    padding: 0.5rem 0.8rem;
    border-radius: 0.4rem;
    font-size: 0.85rem;
    cursor: pointer;
    white-space: nowrap;
    transition: all 0.2s ease;
  }

  .calibrate-button:hover {
    background: rgba(var(--theme-rgb-white), 0.15);
    border-color: rgba(var(--theme-rgb-white), 0.35);
  }

  .calibrate-button:active {
    background: rgba(var(--theme-rgb-white), 0.1);
  }

  .calibrate-button:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .calibrate-message {
    margin: 0;
    font-size: 0.82rem;
    color: rgba(var(--theme-rgb-light-slate), 0.75);
  }

  .calibrate-message.error {
    color: var(--theme-status-danger-soft, #f87171);
  }

  .password-field {
    position: relative;
    display: flex;
    align-items: center;
    width: 100%;
  }

  .password-field input {
    padding-right: 3rem;
  }

  .password-toggle {
    position: absolute;
    right: 0.75rem;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 0.25rem;
    border: none;
    background: transparent;
    color: rgba(var(--theme-rgb-slate), 0.7);
    cursor: pointer;
    transition: color 0.2s ease;
    border-radius: 0.375rem;
  }

  .password-toggle:hover {
    color: rgba(var(--theme-rgb-light-slate), 0.95);
  }

  .password-toggle:focus {
    outline: none;
    color: rgba(var(--theme-rgb-accent), 0.9);
  }

  .speech-test-button {
    align-self: flex-start;
    background: rgba(var(--theme-rgb-accent), 0.12);
    border: 1px solid rgba(var(--theme-rgb-accent), 0.3);
    color: rgba(var(--theme-rgb-white), 0.9);
    padding: 0.6rem 1.2rem;
    border-radius: 0.5rem;
    font-size: 0.88rem;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.2s ease;
  }

  .speech-test-button:hover {
    background: rgba(var(--theme-rgb-accent), 0.22);
    border-color: rgba(var(--theme-rgb-accent), 0.5);
  }

  .speech-test-button:active {
    background: rgba(var(--theme-rgb-accent), 0.16);
  }

  @media (max-width: 40rem) {
    .field-item {
      padding: 1rem;
    }

    .field-item.boolean-field {
      grid-template-columns: minmax(0, 1fr);
      row-gap: 0.85rem;
    }

    .boolean-control {
      justify-content: flex-start;
    }

    .field-group {
      padding: 1rem;
    }

    .integer-field-container {
      align-items: stretch;
      flex-direction: column;
    }

    .calibrate-button {
      align-self: flex-start;
    }
  }
</style>
