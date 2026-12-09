import fs from 'node:fs';
import { createAuthPersistence, type AuthPersistence, type StorageInfo } from '../authDb';
import { hashPassword, verifyPassword, newId, newSessionToken, newResetToken, hashResetToken, hashSessionToken } from './password';
import {
  LOGIN_LOCK_MS,
  LOGIN_MAX_FAILURES,
  MAX_PENDING_PER_IP,
  MAX_PENDING_TOTAL,
  MIN_PASSWORD_LENGTH,
  SESSION_TTL_MS,
  USERNAME_PATTERN,
  RESET_TOKEN_TTL_MS,
  RESET_MAX_PER_IP,
  RESET_IP_WINDOW_MS,
  RESET_ACCOUNT_COOLDOWN_MS,
  toPublic,
  toPublicRequest,
  sanitizeLanding,
  sanitizeNames,
  sanitizeTeam,
  sanitizeContact,
  normalizeStaffId,
  type PageProfilePatch,
  type PublicRequest,
  type PublicUser,
  type RegistrationRequest,
  type RequestStatus,
  type Role,
  type Session,
  type StoredUser,
  type UserContact,
} from './types';

// ============================================================================
// 账号与会话状态（AuthStore）
// ----------------------------------------------------------------------------
//  - 用户/账号申请/看板权限统一由 ../authDb 持久化：默认 SQLite
//    （<dataDir>/portal-auth.db，WAL + 单事务 + 自动滚动备份），老数据首次启动
//    自动从 users.json / requests.json 迁移；无 node:sqlite 时回退 JSON 文件存储。
//  - 会话持久化到同一 SQLite 库（2026-12-09 起）：随机 token 明文只留在浏览器
//    Cookie 与内存，库里只存 sha256；12h 滑动续期，进程重启后会话仍在。
//  - 首次启动自动播种 admin（默认密码，控制台不打印明文，强制首次改密）
//  - 登录失败限流：同来源连续失败 10 次锁 60s
//
// 本文件只有状态与业务规则，不含 HTTP 分发（那是 routes.ts）与调用者解析（guard.ts）。
// ============================================================================

/** 滑动续期写库节流：同一 token 最多每 5 分钟写一次库（避免每个请求一次写） */
const SESSION_PERSIST_INTERVAL_MS = 5 * 60 * 1000;

/**
 * 默认初始管理员密码 —— 只在「全新数据目录第一次播种」时使用。
 *
 * ⚠ 修改这里必须同步三处：`安装与运行说明.md`「首次登录」、`ops/deploy/env_template.txt`
 * 的 `PORTAL_INITIAL_ADMIN_PASSWORD` 注释、门户文档 `docs/development.md` 的鉴权小节。
 * 首次登录会强制改密（mustChangePassword），所以它只是「让新机器能进得去」的跳板，
 * 不是长期口令；交付方可把它写进目标机 .env 覆盖成自己的值。
 */
export const DEFAULT_INITIAL_ADMIN_PASSWORD = 'Admin@12345';

export class AuthStore {
  private users: StoredUser[] = [];
  private requests: RegistrationRequest[] = [];
  private sessions = new Map<string, Session>();
  private failures = new Map<string, { count: number; lockedUntil: number }>();
  // 自助找回密码：token 只存哈希（键=sha256(token)），与 sessions 同为内存态
  private resetTokens = new Map<string, { userId: string; expiresAt: number }>();
  private resetIpStamps = new Map<string, number[]>();
  private resetLastByUser = new Map<string, number>();
  private persistence: AuthPersistence | null = null;
  private loaded = false;

  constructor(private dataDir: string) {}

  /** 持久化实例（惰性创建，避免模块加载时就产生磁盘 IO） */
  private getPersistence(): AuthPersistence {
    if (!this.persistence) this.persistence = createAuthPersistence(this.dataDir);
    return this.persistence;
  }

  /**
   * 首次启动播种管理员账号。
   *
   * 2026-11-19（发布包交付）：初始密码从「每次随机 + 写文件」改为**可配置的默认密码**。
   *
   * 为什么改：旧行为是随机密码写进 `auth-data/initial-admin-password.txt`，安装文档
   * 只能说「去那个文件里找」——目标机没有运维人员时，这一步经常变成「打不开、没账号」。
   * 现在：
   *   1. `PORTAL_INITIAL_ADMIN_PASSWORD` 有值时用它（写在部署根 .env，由启动器导出）；
   *   2. 否则用 `DEFAULT_INITIAL_ADMIN_PASSWORD`（安装说明里写明）；
   *   3. 仍然 `mustChangePassword: true` —— 首次登录**强制改密**，改完才进系统；
   *   4. 仍然把当前密码写进 `initial-admin-password.txt`（600），改完提示删除。
   *
   * 安全边界：`auth-data/` 不进发布包（每条机器各自播种）；默认密码只对「尚未
   * 部署过的新机器」有效，已有的 portal-auth.db 不会被覆盖。请在首次登录后立即改密，
   * 或用 env 指定一个只有交付双方知道的值。
   */
  private seedAdmin(): void {
    const fromEnv = (process.env.PORTAL_INITIAL_ADMIN_PASSWORD || '').trim();
    const password = fromEnv.length >= MIN_PASSWORD_LENGTH ? fromEnv : DEFAULT_INITIAL_ADMIN_PASSWORD;
    if (fromEnv && fromEnv.length < MIN_PASSWORD_LENGTH) {
      console.warn(
        `[auth] PORTAL_INITIAL_ADMIN_PASSWORD 短于 ${MIN_PASSWORD_LENGTH} 位，已忽略并使用默认初始密码。`
      );
    }
    const admin: StoredUser = {
      id: newId(),
      username: 'admin',
      role: 'admin',
      passwordHash: hashPassword(password),
      mustChangePassword: true,
      createdAt: new Date().toISOString(),
    };
    this.users.push(admin);
    this.persist();
    // 2026-10-01 修复：初始密码**不再写入日志/控制台**。此前用 console.warn 打印明文，
    // 而 log/portal_dev.log 会被 B5 那类静态暴露读到，等于把管理员口令写进可下载的文件。
    // 现改为把密码一次性写入数据目录下的受限文件（auth-data/ 已 .gitignore 且在 web 根之外），
    // 日志只提示文件路径；运维首次登录后应删除该文件。
    const pwdFile = `${this.dataDir}${process.platform === 'win32' ? '\\' : '/'}initial-admin-password.txt`;
    try {
      fs.writeFileSync(
        pwdFile,
        `username: admin\npassword: ${password}\n（首次登录会强制修改密码；改完请删除本文件）\n`,
        { encoding: 'utf-8', mode: 0o600 }
      );
      console.warn(
        `[auth] 已创建初始管理员 admin。初始密码已写入：${pwdFile}（首次登录强制改密，改完请删除该文件）。` +
          (fromEnv
            ? '本次密码来自 PORTAL_INITIAL_ADMIN_PASSWORD。'
            : '本次使用默认初始密码（见《安装与运行说明》「首次登录」一节），请登录后立即修改。') +
          '为安全起见不再向控制台/日志输出明文口令。'
      );
    } catch {
      // 写文件失败时也不打印明文；提示操作者可重置密码或查看数据目录。
      console.warn(
        `[auth] 已创建初始管理员 admin，但初始密码文件写入失败。请在数据目录 ${this.dataDir} 下用「重置密码」流程重新设置，不再输出明文口令。`
      );
    }
    console.warn(`[auth] 账号与看板权限的存储位置：${this.storageInfo().location}`);
  }

  /** 写回存储（SQLite 事务 / JSON 原子写）；出错必须打日志，绝不静默吞掉 */
  private persist(): void {
    try {
      this.getPersistence().saveUsers(this.users);
    } catch (e) {
      console.error('[auth] 保存用户数据失败：', e);
    }
  }

  private persistRequests(): void {
    try {
      this.getPersistence().saveRequests(this.requests);
    } catch (e) {
      console.error('[auth] 保存账号申请失败：', e);
    }
  }

  /** 供前端「用户管理」展示：账号/密码哈希/看板权限到底存在哪、有多少备份 */
  storageInfo(): StorageInfo {
    return this.getPersistence().info();
  }

  listUsers(): PublicUser[] {
    this.ensureLoaded();
    return this.users.map(toPublic);
  }

  findById(id: string): StoredUser | undefined {
    this.ensureLoaded();
    return this.users.find((u) => u.id === id);
  }

  findByName(username: string): StoredUser | undefined {
    this.ensureLoaded();
    const name = username.trim().toLowerCase();
    return this.users.find((u) => u.username === name);
  }

  verifyCredentials(username: string, password: string): StoredUser | null {
    const user = this.findByName(username);
    if (!user || !verifyPassword(password, user.passwordHash)) return null;
    return user;
  }

  /**
   * 工号唯一性校验（2026-11-06 加）：同一工号不能同时挂在两个账号或两条待审申请上。
   * 只做应用层校验，不建数据库唯一索引 —— JSON 兜底后端与历史数据都要走同一套口径，
   * 而且存量账号该字段为空，建索引也挡不住「空值」以外的边界。
   * 冲突抛 'staff_id_taken'，由 routes.ts 映射成 409。
   */
  private assertStaffIdAvailable(
    staffId: string | undefined,
    opts: { excludeUserId?: string; excludeRequestId?: string } = {}
  ): void {
    const key = normalizeStaffId(staffId);
    if (!key) return;
    if (
      this.users.some(
        (u) => u.id !== opts.excludeUserId && normalizeStaffId(u.staffId) === key
      )
    ) {
      throw new Error('staff_id_taken');
    }
    if (
      this.requests.some(
        (r) =>
          r.id !== opts.excludeRequestId &&
          r.status === 'pending' &&
          normalizeStaffId(r.staffId) === key
      )
    ) {
      throw new Error('staff_id_taken');
    }
  }

  createUser(
    username: string,
    password: string,
    role: Role,
    team?: unknown,
    contact?: unknown
  ): PublicUser {
    this.ensureLoaded();
    const clean = sanitizeContact(contact);
    this.assertStaffIdAvailable(clean.staffId);
    const user: StoredUser = {
      id: newId(),
      username: username.trim().toLowerCase(),
      role,
      passwordHash: hashPassword(password),
      mustChangePassword: true,
      createdAt: new Date().toISOString(),
      // 建号时直接归属团队：非法值视为未指派，不静默保留脏数据
      team: team == null || team === '' ? null : (sanitizeTeam(team) ?? null),
      ...clean,
    };
    this.users.push(user);
    this.persist();
    return toPublic(user);
  }

  deleteUser(id: string): boolean {
    this.ensureLoaded();
    const before = this.users.length;
    this.users = this.users.filter((u) => u.id !== id);
    if (this.users.length === before) return false;
    this.destroySessionsForUser(id);
    this.persist();
    return true;
  }

  /** 重置/修改密码；重置他人密码时强制其下次登录改密 */
  setPassword(id: string, password: string, mustChange: boolean): PublicUser | null {
    this.ensureLoaded();
    const user = this.users.find((u) => u.id === id);
    if (!user) return null;
    user.passwordHash = hashPassword(password);
    user.mustChangePassword = mustChange;
    this.persist();
    return toPublic(user);
  }

/**
 * 更新账号的「页面配置」（落地页 + 可见范围白名单 + 团队归属）。
 * 只处理显式传入的字段：缺省 = 不改；显式传 null = 清除该维度限制。
 */
setProfile(id: string, patch: PageProfilePatch): PublicUser | null {
  this.ensureLoaded();
  const user = this.users.find((u) => u.id === id);
  if (!user) return null;
  if (patch.landing !== undefined) {
    user.landing = patch.landing ? sanitizeLanding(patch.landing) : undefined;
  }
  if (patch.allowedGroups !== undefined) {
    user.allowedGroups = patch.allowedGroups === null ? null : sanitizeNames(patch.allowedGroups);
  }
  if (patch.allowedCards !== undefined) {
    user.allowedCards = patch.allowedCards === null ? null : sanitizeNames(patch.allowedCards);
  }
  // team：显式传 null = 清除团队归属（回到「不跳转」）；传合法 id = 指派。
  // ⚠️ 传认不得的值一律当成「未指派」，不静默保留旧值 —— 避免管理员
  //   以为自己改成功了、实际账号还留在旧团队里（那正是权限事故）。
  if (patch.team !== undefined) {
    user.team = patch.team === null ? null : (sanitizeTeam(patch.team) ?? null);
  }
  /* 联系资料（2026-11-06）：缺省 = 不改；null / 空串 = 清除。
     先在临时对象里算完再校验再落值 —— 工号冲突时不能把内存里的 user 改一半。 */
  const contactKeys: (keyof UserContact)[] = ['staffId', 'phone', 'email'];
  const nextContact: UserContact = {};
  for (const key of contactKeys) {
    const raw = patch[key];
    if (raw === undefined) continue;
    nextContact[key] =
      raw === null ? undefined : sanitizeContact({ [key]: raw })[key];
  }
  if (Object.keys(nextContact).length > 0) {
    const finalStaffId =
      'staffId' in nextContact ? nextContact.staffId : user.staffId;
    this.assertStaffIdAvailable(finalStaffId, { excludeUserId: id });
    for (const key of contactKeys) {
      if (!(key in nextContact)) continue;
      if (nextContact[key]) user[key] = nextContact[key];
      else delete user[key];
    }
  }
  this.persist();
  return toPublic(user);
}

  /**
   * 分组改名/删除后迁移各账号白名单里的旧组名（跨文件一致性）。
   *  - to 传新组名 → 白名单中的 from 替换为 to
   *  - to 为 null（分组被删除）→ 从白名单移除 from（取最小权限，避免顺带放开其他分组的看板）
   * 返回受影响账号数，供前端提示管理员；不迁移会导致被授权账号登录后看到空目录。
   */
  remapGroup(from: string, to: string | null): number {
    this.ensureLoaded();
    let affected = 0;
    for (const user of this.users) {
      if (!Array.isArray(user.allowedGroups) || !user.allowedGroups.includes(from)) continue;
      const next = user.allowedGroups.filter((g) => g !== from);
      if (to && !next.includes(to)) next.push(to);
      user.allowedGroups = next;
      affected += 1;
    }
    if (affected > 0) this.persist();
    return affected;
  }

  countAdmins(): number {
    this.ensureLoaded();
    return this.users.filter((u) => u.role === 'admin').length;
  }

  // —— 账号申请（与账号同库：SQLite 的 registration_requests 表 / JSON 的 requests.json）——

  ensureLoaded(): void {
    if (this.loaded) return;
    this.loaded = true;
    const snapshot = this.getPersistence().load();
    this.users = snapshot.users;
    this.requests = snapshot.requests;
    // 只有「此前确实不存在任何数据文件」时才播种初始 admin。
    // 旧实现是在 users.json 解析失败时也走这条路 —— 会用一个全新 admin 覆盖整个账号表。
    if (this.users.length === 0 && snapshot.fresh) this.seedAdmin();
    this.loadPersistedSessions();
  }

  /**
   * 启动时把未过期的会话从库里装回内存。
   * 这是 2026-12-09 那次"门户重启 → 全员静默登出 → 组件 401 白屏"的正面修复：
   * 进程重启不再等于会话清零，浏览器里的 token 继续有效。
   */
  private loadPersistedSessions(): void {
    let rows: {
      tokenHash: string;
      userId: string;
      createdAt: number;
      expiresAt: number;
      lastSeenAt: number;
    }[];
    try {
      rows = this.getPersistence().loadSessions();
    } catch (e) {
      console.error('[auth] 读取持久化会话失败（本次按无会话启动）：', e);
      return;
    }
    const now = Date.now();
    for (const row of rows) {
      if (!row.tokenHash || !row.userId || row.expiresAt <= now) continue;
      this.sessions.set(row.tokenHash, {
        userId: row.userId,
        createdAt: row.createdAt,
        expiresAt: row.expiresAt,
        lastSeenAt: row.lastSeenAt,
        persistedAt: now,
      });
    }
    try {
      this.getPersistence().deleteExpiredSessions(now);
    } catch (e) {
      console.error('[auth] 清理库内过期会话失败：', e);
    }
  }

  /** 提交申请；失败时抛 Error，message 为机器可读的原因码 */
  createRegistrationRequest(
    username: string,
    password: string,
    note: string,
    ip: string,
    contact?: unknown
  ): PublicRequest {
    this.ensureLoaded();
    const name = username.trim().toLowerCase();
    if (!USERNAME_PATTERN.test(name)) throw new Error('invalid_username');
    if (password.length < MIN_PASSWORD_LENGTH) throw new Error('password_too_short');
    if (this.users.some((u) => u.username === name)) throw new Error('username_taken');
    if (this.requests.some((r) => r.username === name && r.status === 'pending')) {
      throw new Error('request_pending');
    }
    const pending = this.requests.filter((r) => r.status === 'pending');
    if (pending.length >= MAX_PENDING_TOTAL) throw new Error('too_many_requests');
    if (pending.filter((r) => r.ip === ip).length >= MAX_PENDING_PER_IP) {
      throw new Error('too_many_requests');
    }
    // 申请人填的联系资料（可选）；工号冲突按 409 回给前端
    const clean = sanitizeContact(contact);
    this.assertStaffIdAvailable(clean.staffId);
    const record: RegistrationRequest = {
      id: newId(),
      username: name,
      passwordHash: hashPassword(password),
      note: note.slice(0, 500),
      status: 'pending',
      createdAt: new Date().toISOString(),
      ip,
      ...clean,
    };
    this.requests.push(record);
    this.persistRequests();
    console.warn(`[auth] 新账号申请：${name}（来自 ${ip}），等待管理员审批`);
    return toPublicRequest(record);
  }

  listRequests(status?: RequestStatus): PublicRequest[] {
    this.ensureLoaded();
    const list = status ? this.requests.filter((r) => r.status === status) : this.requests;
    return list.map(toPublicRequest).sort((a, b) => (a.createdAt < b.createdAt ? 1 : -1));
  }

  countPendingRequests(): number {
    this.ensureLoaded();
    return this.requests.filter((r) => r.status === 'pending').length;
  }

  /** 批准：用申请时暂存的密码哈希直接建号（管理员全程看不到明文密码）。
      联系资料随申请一起带到账号上 —— 这是「申请时填了却不生效」的旧断点。 */
  approveRegistrationRequest(
    id: string,
    role: Role,
    byUsername: string
  ): { user: PublicUser; request: PublicRequest } | null {
    this.ensureLoaded();
    const record = this.requests.find((r) => r.id === id && r.status === 'pending');
    if (!record) return null;
    if (this.users.some((u) => u.username === record.username)) return null;
    const clean = sanitizeContact(record);
    // 申请提交后、审批前可能有别的账号占用了同一工号，故这里再校验一次；
    // 排除本条申请自身，否则永远和自己冲突。
    this.assertStaffIdAvailable(clean.staffId, { excludeRequestId: record.id });
    const user: StoredUser = {
      id: newId(),
      username: record.username,
      role,
      passwordHash: record.passwordHash,
      mustChangePassword: true,
      createdAt: new Date().toISOString(),
      ...clean,
    };
    this.users.push(user);
    record.status = 'approved';
    record.decidedAt = user.createdAt;
    record.decidedBy = byUsername;
    this.persist();
    this.persistRequests();
    console.warn(`[auth] 账号申请已批准：${record.username}（审批人 ${byUsername}，角色 ${role}）`);
    return { user: toPublic(user), request: toPublicRequest(record) };
  }

  /** 驳回：仅标记状态，不建号 */
  rejectRegistrationRequest(id: string, byUsername: string): PublicRequest | null {
    this.ensureLoaded();
    const record = this.requests.find((r) => r.id === id && r.status === 'pending');
    if (!record) return null;
    record.status = 'rejected';
    record.decidedAt = new Date().toISOString();
    record.decidedBy = byUsername;
    this.persistRequests();
    return toPublicRequest(record);
  }

  // —— 会话（内存 + 持久化，2026-12-09）——
  // 内存里仍以 tokenHash 为键：明文 token 只出现在 Cookie 与返回给前端的响应里，
  // 库里/内存里都不留明文（库泄露 = 会话泄露，不能接受）。

  createSession(userId: string): string {
    this.ensureLoaded();
    this.purgeExpiredSessions();
    const token = newSessionToken();
    const now = Date.now();
    const session: Session = {
      userId,
      createdAt: now,
      expiresAt: now + SESSION_TTL_MS,
      lastSeenAt: now,
    };
    const tokenHash = hashSessionToken(token);
    this.sessions.set(tokenHash, session);
    this.persistSession(tokenHash, session);
    return token;
  }

  /** 校验 token 并滑动续期；无效/过期返回 null */
  getUserByToken(token: string): PublicUser | null {
    this.ensureLoaded();
    const tokenHash = hashSessionToken(token);
    const session = this.sessions.get(tokenHash);
    if (!session) return null;
    const now = Date.now();
    if (session.expiresAt < now) {
      this.sessions.delete(tokenHash);
      this.safeDeleteSession(tokenHash);
      return null;
    }
    const user = this.users.find((u) => u.id === session.userId);
    if (!user) {
      this.sessions.delete(tokenHash);
      this.safeDeleteSession(tokenHash);
      return null;
    }
    session.expiresAt = now + SESSION_TTL_MS;
    session.lastSeenAt = now;
    /* 滑动续期写库节流：每个请求都写会把库和 WAL 打满。
       内存里的过期时间每个请求都续，落库最多 5 分钟一次 —— 最坏情况是
       进程崩溃时丢掉最近 5 分钟的续期，但会话本身不会因此提前过期。 */
    if (!session.persistedAt || now - session.persistedAt >= SESSION_PERSIST_INTERVAL_MS) {
      this.persistSession(tokenHash, session);
    }
    return toPublic(user);
  }

  destroySession(token: string): void {
    const tokenHash = hashSessionToken(token);
    this.sessions.delete(tokenHash);
    this.safeDeleteSession(tokenHash);
  }

  destroySessionsForUser(userId: string): void {
    for (const [tokenHash, session] of this.sessions) {
      if (session.userId === userId) this.sessions.delete(tokenHash);
    }
    try {
      this.getPersistence().deleteSessionsForUser(userId);
    } catch (e) {
      console.error('[auth] 按用户清理会话写库失败：', e);
    }
  }

  private purgeExpiredSessions(): void {
    const now = Date.now();
    for (const [tokenHash, session] of this.sessions) {
      if (session.expiresAt < now) this.sessions.delete(tokenHash);
    }
    try {
      this.getPersistence().deleteExpiredSessions(now);
    } catch (e) {
      console.error('[auth] 清理过期会话写库失败：', e);
    }
  }

  private persistSession(tokenHash: string, session: Session): void {
    try {
      this.getPersistence().upsertSession({
        tokenHash,
        userId: session.userId,
        createdAt: session.createdAt,
        expiresAt: session.expiresAt,
        lastSeenAt: session.lastSeenAt,
      });
      session.persistedAt = Date.now();
    } catch (e) {
      /* 写库失败不阻断登录：本次会话至少在本进程内存里有效。
         但这意味着重启后会丢，必须留下日志。 */
      console.error('[auth] 会话写库失败（本次仅内存有效）：', e);
    }
  }

  private safeDeleteSession(tokenHash: string): void {
    try {
      this.getPersistence().deleteSession(tokenHash);
    } catch (e) {
      console.error('[auth] 删除会话写库失败：', e);
    }
  }

  // —— 登录失败限流（按来源 IP，内存）——

  isLocked(ip: string): boolean {
    const record = this.failures.get(ip);
    return !!record && record.lockedUntil > Date.now();
  }

  recordFailure(ip: string): void {
    const record = this.failures.get(ip) || { count: 0, lockedUntil: 0 };
    record.count += 1;
    if (record.count >= LOGIN_MAX_FAILURES) {
      record.lockedUntil = Date.now() + LOGIN_LOCK_MS;
      record.count = 0;
    }
    this.failures.set(ip, record);
  }

  clearFailures(ip: string): void {
    this.failures.delete(ip);
  }

  // —— 自助找回密码（内存，与 sessions 同寿命：服务重启后链接失效，需重新发起）——

  private purgeExpiredResets(): void {
    const now = Date.now();
    for (const [key, rec] of this.resetTokens) {
      if (rec.expiresAt < now) this.resetTokens.delete(key);
    }
  }

  /**
   * IP 配额：每次找回请求都计数（含不存在的账号，防枚举刷量）。
   * 返回 false = 超配额（调用方回 429）；窗口外的旧计数顺手清掉。
   */
  resetRequestAllowed(ip: string): boolean {
    const now = Date.now();
    const stamps = (this.resetIpStamps.get(ip) || []).filter((t) => now - t < RESET_IP_WINDOW_MS);
    if (stamps.length >= RESET_MAX_PER_IP) {
      this.resetIpStamps.set(ip, stamps);
      return false;
    }
    stamps.push(now);
    this.resetIpStamps.set(ip, stamps);
    return true;
  }

  /**
   * 生成一次性重置 token；返回原始 token（仅供发邮件），内部只存哈希。
   * 同一账号处于冷却期则返回 null（静默跳过，调用方仍回统一响应，不泄露账号是否存在）。
   * 发起新 token 时作废该账号此前的旧 token（只保留最新一个）。
   */
  createPasswordReset(userId: string): string | null {
    const now = Date.now();
    const last = this.resetLastByUser.get(userId) || 0;
    if (now - last < RESET_ACCOUNT_COOLDOWN_MS) return null;
    this.purgeExpiredResets();
    for (const [key, rec] of this.resetTokens) {
      if (rec.userId === userId) this.resetTokens.delete(key);
    }
    const token = newResetToken();
    this.resetTokens.set(hashResetToken(token), { userId, expiresAt: now + RESET_TOKEN_TTL_MS });
    this.resetLastByUser.set(userId, now);
    return token;
  }

  /**
   * 校验并消费重置 token（一次性）：有效且未过期返回 userId 并立即删除，否则 null。
   * 先删再回 —— 无论后续设密码成败，这个 token 都不能再用第二次。
   */
  consumePasswordReset(token: string): string | null {
    const key = hashResetToken(token);
    const rec = this.resetTokens.get(key);
    if (!rec) return null;
    this.resetTokens.delete(key);
    if (rec.expiresAt < Date.now()) return null;
    return rec.userId;
  }
}

// —— 单例（进程内唯一，供 vite 插件与各端点共享同一份状态）——
let singleton: AuthStore | null = null;

export function getAuthStore(dataDir: string): AuthStore {
  if (!singleton) singleton = new AuthStore(dataDir);
  return singleton;
}
