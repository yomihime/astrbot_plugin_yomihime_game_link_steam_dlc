import {metric as formatMetric} from './metric.js';
import {primaryForm} from './template-adapter.js';

export function renderCS2(projection, target, {node, t, choiceLabel, displayLabel}) {
  const metric = value => formatMetric(value, t);
  if (!['profile', 'stats', 'match', 'recent'].includes(projection.kind)) return;
  const data = projection.data;
  const text = value => typeof value === 'string' && value ? value : t('query.unknown');
  const score = row => `${metric(row?.scores?.[0])} : ${metric(row?.scores?.[1])}`;
  const kda = row => `${metric(row?.kills)}/${metric(row?.deaths)}/${metric(row?.assists)}`;
  const table = (columns, rows) => {
    const wrap = node('div', undefined, 'steam-dlc-table'), element = node('table'), head = node('tr');
    head.append(...columns.map(value => node('th', value))); element.append(head);
    for (const values of rows) {
      const row = node('tr'); row.append(...values.map(value => node('td', value))); element.append(row);
    }
    wrap.append(element); target.append(wrap);
  };
  const coverage = () => displayLabel({platform_recorded: t('query.recordedByPlatform'), recorded_official: t('choice.officialMatchesRecordedByPerfectWorld'), recent_first_page: t('query.firstBatchOfRecentSamples'), recent_player_summary: t('query.limitedRecentPlayerSummary')}, projection.coverage, t('query.coverageUnknown'));
  const full = projection.detail_level === 'full_match';
  if (['profile', 'stats'].includes(projection.kind)) {
    target.append(node('p', () => t('query.sourceCoverage', {source: choiceLabel(projection.platform), coverage: coverage()}), 'steam-dlc-hint'));
    if (projection.kind === 'profile') {
      const rank = data.rank || {};
      const rankValue = () => typeof rank.value === 'string' && rank.value.trim() && !/^[+-]?[\d.]+$/u.test(rank.value) ? rank.value : metric(rank.value);
      target.append(node('p', () => t('query.playerRank', {player: text(data.nickname), account: text(data.account_id || projection.target?.id), rank: rankValue(), score: metric(rank.score)})));
    }
    const metrics = data.metrics || {};
    table([() => t('query.matches'), 'K/D', 'rating', 'PW rating', 'ADR', 'RWS', () => t('query.winRate')], [[...['matches', 'kd', 'rating', 'pw_rating', 'adr', 'rws', 'win_rate'].map(key => () => metric(metrics[key]))]]);
    target.append(node('p', () => t('query.missingValuesStayUnknown'), 'steam-dlc-hint'));
    return;
  }
  target.append(node('p', () => t('query.sourceCoverageDetail', {source: choiceLabel(projection.platform), coverage: coverage(), detail: displayLabel({full_match: t('query.fullMatch'), player_summary: t('query.playerSummary')}, projection.detail_level, t('query.detailCoverageUnknown'))}), 'steam-dlc-hint'));
  if (projection.detail_level === 'player_summary') target.append(node('p', () => t('query.thisSourceProvidesASummaryOf'), 'steam-dlc-hint'));
  if (projection.unavailable_reason && projection.unavailable_reason !== 'full_match_detail_unavailable') target.append(node('p', () => t('query.someDetailsAreUnavailable'), 'steam-dlc-hint'));
  target.append(node('p', () => t('query.missingValuesStayUnknown'), 'steam-dlc-hint'));
  if (projection.kind === 'recent') {
    if (!Array.isArray(data.matches) || !data.matches.length) {
      target.append(node('p', () => t('query.noMatchesInSample'))); return;
    }
    table([() => t('query.match'), () => t('query.map'), () => t('query.score'), 'K/D/A', 'rating', 'PW rating', 'ADR'], data.matches.map(row => [() => text(row?.match_id), () => text(row?.map), () => score(row), () => kda(row), () => metric(row?.rating), () => metric(row?.pw_rating), () => metric(row?.adr)]));
    return;
  }
  target.append(node('p', () => t('query.matchSummary', {match: text(data.match_id), map: text(data.map), score: score(data)})));
  if (!full) {
    target.append(node('p', () => t('query.playerMetrics', {player: text(data.focus?.id || projection.target?.id), kda: kda(data), rating: metric(data.rating), pwRating: metric(data.pw_rating), adr: metric(data.adr)})));
    return;
  }
  if (data.focus && typeof data.focus === 'object') target.append(node('p', () => t('query.focusMetrics', {player: text(data.focus.nickname), account: text(data.focus.account_id), kda: kda(data.focus), rating: metric(data.focus.rating), pwRating: metric(data.focus.pw_rating), adr: metric(data.focus.adr)})));
  if (!Array.isArray(data.players) || !data.players.length) {
    target.append(node('p', () => t('query.noUsableRoster'))); return;
  }
  table([() => t('query.player'), () => t('query.account'), () => t('query.team'), 'K/D/A', 'rating', 'PW rating', 'ADR'], data.players.map(row => [() => text(row?.nickname), () => text(row?.account_id), () => metric(row?.team), () => kda(row), () => metric(row?.rating), () => metric(row?.pw_rating), () => metric(row?.adr)]));
  }

export function mountCs2Query(root, {
  options, copy, node, listen, field: publicField, active, setPending, say,
  renderPreview, renderResult, revokePreviews, revokeAccess, isAuthorityError,
}) {
  const t = copy.text;
  let pending = false, previewGeneration = 0;
  const primary = primaryForm(root, {...options, copy}, {id: 'query', legacyLabel: () => t('query.search'), className: 'steam-dlc-public-form'});
  const {body: queryForm, actions} = primary;
  const result = node('section', undefined, 'steam-dlc-public-result'); result.setAttribute('aria-live', 'polite');
  const grid = options.presentation?.grid(queryForm) || queryForm;
  const account = publicField(grid, 'account', () => t('query.playerAccountSteamid645eDomain'));
  account.required = true;
  const action = publicField(grid, 'action', () => t('query.searchType'), ['profile', 'recent', 'stats', 'last', 'match'], 'profile');
  const platform = publicField(grid, 'platform', () => t('query.source'), ['perfect', 'official', '5e'], 'perfect');
  const season = publicField(grid, 'season', () => t('query.seasonOptional'));
  const limit = publicField(grid, 'limit', () => t('query.recentMatchesToShow'), null, '5'); limit.type = 'number'; limit.min = '1'; limit.max = '20'; limit.step = '1';
  const matchId = publicField(grid, 'match_id', () => t('query.sourceMatchId'));
  const focus = publicField(grid, 'focus', () => t('query.matchFocusAccountOptional'));
  const fields = () => {
    season.disabled = !['profile', 'stats'].includes(action.value);
    limit.disabled = action.value !== 'recent'; matchId.disabled = action.value !== 'match'; focus.disabled = action.value !== 'match';
    matchId.required = action.value === 'match';
  };
  listen(action, 'change', fields); fields();
  root.append(node('p', () => t('query.webLookupsAlwaysRequireAnExplicit'), 'steam-dlc-hint'));
  if (!options.presentation?.template) root.append(node('h3', () => t('section.queryCriteria')));
  queryForm.append(actions);
  let failedPreview = null, formRevision = 0;
  const recovery = node('div', undefined, 'steam-dlc-actions'); recovery.hidden = true;
  const retry = node('button', () => t('query.retryCardPreview'), 'ui-button'); retry.type = 'button'; retry.dataset.action = 'query-preview-retry';
  const textOnly = node('button', () => t('query.searchForTextDetailsOnly'), 'ui-button'); textOnly.type = 'button'; textOnly.dataset.action = 'query-text-only';
  recovery.append(retry, textOnly);
  // Form edits do not cancel the in-flight request: its finally still owns
  // releasing pending. They only invalidate recovery of its captured target.
  const clearRecovery = () => {formRevision += 1; failedPreview = null; recovery.hidden = true;};
  listen(queryForm, 'input', clearRecovery); listen(queryForm, 'change', clearRecovery);
  const syncQuery = () => {
    primary.sync(!active(), pending);
    for (const button of [...actions.querySelectorAll('button'), retry, textOnly]) button.setAttribute('aria-disabled', String(!active() || pending));
    for (const input of queryForm.querySelectorAll('input,select')) input.disabled = !active();
    if (active()) fields();
  };
  const clearQuery = () => {
    clearRecovery(); pending = false; setPending(false);
    previewGeneration += 1; revokePreviews(); result.replaceChildren(); syncQuery();
  };
  const run = async (statusOnly, mode = 'normal') => {
    if (!active() || pending) return;
    const explicitRecovery = mode !== 'normal';
    if (explicitRecovery && (!failedPreview || failedPreview.formRevision !== formRevision)) return;
    const parameters = explicitRecovery ? {...failedPreview.parameters} : statusOnly ? {} : {account: account.value.trim()};
    if (!statusOnly && !explicitRecovery && (!parameters.account || ![...queryForm.querySelectorAll('input,select')].every(input => input.checkValidity()))) { say(() => t('query.enterAnExplicitAccountAndCheck'), 'error'); return; }
    if (!statusOnly && !explicitRecovery) {
      Object.assign(parameters, {action: action.value, platform: platform.value});
      if (!season.disabled && season.value.trim()) parameters.season = season.value.trim();
      if (!limit.disabled) parameters.limit = Number(limit.value);
      if (!matchId.disabled) parameters.match_id = matchId.value.trim();
      if (!focus.disabled && focus.value.trim()) parameters.focus = focus.value.trim();
    }
    const withPreview = parameters.action === 'profile' && mode !== 'text';
    const submittedRevision = formRevision;
    const ticket = ++previewGeneration; pending = true; recovery.hidden = true; revokePreviews(); result.replaceChildren(node('p', () => t('query.queryingTheSource'))); setPending(pending); syncQuery();
    try {
      const response = await options.services[withPreview ? 'preview' : 'invoke']('query', parameters);
      if (!active() || ticket !== previewGeneration) return;
      if (withPreview && response?.status === 'error') {
        // Core preserves error.code while replacing the provider message.
        // Known source errors have actionable guidance; module_unavailable
        // can also mean rendering failed and needs explicit preview recovery.
        const guidance = new Map([
          ['auth_required', () => t('query.error.authRequired')],
          ['auth_expired', () => t('query.error.authExpired')],
          ['rate_limited', () => t('query.error.rateLimited')],
          ['parameter_error', () => t('query.error.invalidParameters')],
          ['not_public', () => t('query.error.notPublic')],
          ['not_found', () => t('query.error.notFound')],
          ['no_records', () => t('query.error.noRecords')],
          ['unparsed', () => t('query.error.unparsed')],
          ['upstream_error', () => t('query.error.upstreamUnavailable')],
        ]).get(response.schema_version === 1 ? response.error?.code : null);
        if (!guidance) throw Error('preview_unavailable');
        failedPreview = null;
        result.replaceChildren(node('p', guidance, 'steam-dlc-field-error'));
        say(() => t('query.theLookupDidNotFinishFollow'), 'warning');
        return;
      }
      const success = withPreview ? renderPreview(response, result) : renderResult(response, result);
      failedPreview = null;
      if (response.status === 'needs_selection') say(() => t('query.aSelectionIsRequiredFollowThe'), 'warning');
      else say(success ? () => t('query.sourceResultsUpdated') : () => t('query.theLookupDidNotFinishCheck'), success ? 'success' : 'warning');
    } catch (error) {
      if (!active() || ticket !== previewGeneration) return;
      revokePreviews();
      if (isAuthorityError(error)) {
        clearQuery(); revokeAccess();
        for (const input of queryForm.querySelectorAll('input,select')) input.value = '';
        syncQuery();
        say(() => t('query.pageAuthorizationOrRuntimeContextChanged'), 'error'); return;
      }
      const canRecover = withPreview && submittedRevision === formRevision;
      failedPreview = canRecover ? {parameters: {...parameters}, formRevision: submittedRevision} : null;
      recovery.hidden = !canRecover;
      result.replaceChildren(node('p', () => canRecover ? t('query.cardPreviewDidNotFinishNo') : t('query.theRequestDidNotFinishOr'), 'steam-dlc-field-error'));
      say(() => t('query.noVerifiedResultWasObtained'), 'error');
    } finally {
      if (active() && ticket === previewGeneration) { pending = false; setPending(pending); syncQuery(); }
    }
  };
  listen(retry, 'click', () => { void run(false, 'preview'); });
  listen(textOnly, 'click', () => { void run(false, 'text'); });
  const unbind = primary.bind(() => run(false));
  const status = node('button', () => t('status.refreshSourceStatus'), 'ui-button'); status.type = 'button'; status.dataset.action = 'query-status';
  listen(status, 'click', () => { void run(true); }); actions.append(status);
  root.append(queryForm);
  primary.result(recovery, node('h3', () => t('status.searchResults')), result);
  options.presentation?.actions(actions);
  void run(true);
  return {
    setAvailable: clearQuery,
    dispose() { clearQuery(); unbind(); },
  };
}
