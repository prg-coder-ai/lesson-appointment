package com.reservation.controller;

import com.reservation.common.Result;
import com.reservation.entity.Appointment;
import com.reservation.entity.CourseSchedule;
import com.reservation.dto.*;/*.ScheduleCreateDTO; 
import com.reservation.entity.IncSiteBody;
import com.reservation.entity.StatusBody;
import com.reservation.entity.SchedulePO;
import com.reservation.entity.ScheduleVO;
import com.reservation.entity.ScheduleGenerateDTO;*/

import com.reservation.service.CourseScheduleService; 
import com.reservation.service.CourseService;
import  com.reservation.common.ScheduleGenerator; 
import com.reservation.exception.BusinessException;
import com.reservation.exception.NoPermissionException;
import com.reservation.service.ClassroomEventPushService;
import com.reservation.utils.PermissionCheck;
import com.reservation.utils.TenantContext;
import com.reservation.utils.TermMsg;
import com.reservation.audit.Audit;
import com.reservation.audit.AuditAction;

import com.reservation.query.*;
import com.reservation.common.*;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;
import org.springframework.validation.annotation.Validated;
//import jakarta.annotation.Resource;
import java.util.List;
import java.util.Map;
import java.util.Set;
import lombok.extern.slf4j.Slf4j;
//import java.time.*;
// /course/schedule-->/schedule
@RestController
@RequestMapping("/api/v1/schedule")
@Slf4j
public class ScheduleController {

    @Autowired
    private CourseScheduleService scheduleService;
    @Autowired
    private PermissionCheck permissionCheck;
    /** 排期归属校验用（schedule → course → teacherId，见 resolveAssignTeacher） */
    @Autowired
    private CourseService courseService;
    /** 排期事件推送（我的课堂「同步课堂」用：把缺失的课次课堂补建出来） */
    @Autowired
    private ClassroomEventPushService classroomEventPushService;
    /**
     * 「今日课程」以课次为主轴取数用（2026-11-30）。
     *
     * <p>刻意注入 Mapper 而不是 AppointmentService：后者与 CourseScheduleService 已经互相
     * 依赖（Service 建课次要反查排期），再从 Controller 拉一条服务依赖只会把环拉得更长；
     * 这里要的只是「按 bookingId 集合 + 时间窗取行」，用 BaseMapper 足够。
     */
    @Autowired
    private com.reservation.mapper.BookingMapper bookingMapper;
    @Autowired
    private com.reservation.mapper.AppointmentMapper appointmentMapper;
    // 创建排期
    @PostMapping("/create")
    @Audit(action = AuditAction.SCHEDULE_CREATE, resourceType = "schedule")
    @ResponseBody
    public Result<Map<String, String>>  createSchedule(@Validated @RequestBody ScheduleCreateDTO dto,
                                                   @RequestHeader("Authorization") String token) {
         permissionCheck.checkTeacherOrAdmin(token);
         Map<String, String> resultMap = scheduleService.createSchedule(dto);//////TBD: local->UTC switch
        return Result.success(resultMap,"ok");
    }

    // 修改排期
    @PostMapping("/update")
    @ResponseBody
    public Result<Map<String, String>> updateSchedule(@Validated @RequestBody ScheduleCreateDTO dto,
                                      @RequestHeader("Authorization") String token) {
        permissionCheck.checkTeacherOrAdmin(token);
        Map<String, String> rst = scheduleService.update(dto); // TBD: local->UTC switch
        return Result.success(rst,"更新成功");
    }

 // 更新可用数incSiteBody { "inc":1、-1 ，"id":scheduleId)
    @PostMapping("/incSite")
    @ResponseBody
    public Result<String> ScheduleIncSite(@Validated @RequestBody IncSiteBody dto,
                                    @RequestHeader("Authorization") String token) {
         permissionCheck.checkTeacherOrAdmin(token);
        String scheduleId = scheduleService.updateScheduleSites(dto);
        return Result.success(scheduleId,"");
    }
    
    // 更新状态 (scheduleId，status)
    @PostMapping("/updateStatus")
     @ResponseBody
    public Result<String> updateStatus(@Validated @RequestBody StatusBody dto) { 

        String scheduleId = scheduleService.updateStatus(dto);////TBD: local->UTC switch
     //  log.debug("updateStatus:" + dto);
        return Result.success(scheduleId,"");
    }
    
    // 查询排期详情（不含展开后的实例，用于前端展示）
    @GetMapping("/detail/{id}")
     @ResponseBody
    public Result<CourseSchedule> getScheduleDetail(@PathVariable String id) {
        CourseSchedule schedule = scheduleService.selectById(id);////TBD: UTC-->local switch
        return Result.success(   schedule,"ok");
    }

//输入可能的检索参数，暂保留
    @GetMapping("/list")
     @ResponseBody
    public Result<List<ScheduleCreateDTO>> getScheduleList(@Validated  @RequestBody(required = false) ScheduleCreateDTO dtoA,
                   @RequestHeader("Authorization") String token) {
                     ScheduleCreateDTO dto = new ScheduleCreateDTO();
                             System.out .println("getScheduleList dto:" + dtoA);
              dto.setScheduleId(null); 
              dto.setStartDate(null);
              dto.setAvailableSites(null);
              dto.setStartTime(null);
              dto.setEndTime(null);
              dto.setRepeatType(null);
              dto.setRepeatInterval(null);
              dto.setRepeatDays(null);
          
               dto.setStatus("active");
               
              dto.setTimeZone(null);
         
              dto.setCourseId(null); // courseId


        List<ScheduleCreateDTO> schedules = scheduleService.selectList(dto); //TBD: UTC-->local switch
        return Result.success(schedules,"ok");
    }
 
    @PostMapping("/page")
    @ResponseBody
    public Result<PageResult<ScheduleCreateDTO>> filterListPage(@RequestBody ScheduleQueryPage query) {
          
         try {
           PageResult <ScheduleCreateDTO> rs = scheduleService.selectListPage(query);
           
             return Result.success(rs,"ok");
            } catch (RuntimeException e) {
                 // log.debug("filterList fail: " + e.getMessage());
             // 按异常语义给码（Business→400 / NoPermission→403 / 未找到→404 / 其余 500），
             // 与 GlobalExceptionHandler 的映射表一致，避免两条路径 code 分叉。
             return ErrorCodes.fail(e);
        } 
    }

    @GetMapping("/selectByCourseId/{courseId}")
     @ResponseBody
    public Result<List<ScheduleCreateDTO>> getScheduleByCourseId(@PathVariable String courseId, 
     @RequestParam(required = false) String status,
    @RequestHeader("Authorization") String token) {

    //    log.debug("selectByCourseId status:" +status);

              ScheduleCreateDTO dto = new ScheduleCreateDTO();
              
              dto.setScheduleId(null);
             // dto.setCourseId(null);
             // dto.setCourseName(null);
             //  dto.setTeacherId(null);
             // dto.setTeacherName(null);
              dto.setStartDate(null);
              dto.setAvailableSites(null);
              dto.setStartTime(null);
              dto.setEndTime(null);
              dto.setRepeatType(null);
              dto.setRepeatInterval(null);
              dto.setRepeatDays(null);
              if(status!= null)
               dto.setStatus(status);
              else
              dto.setStatus(null);

              dto.setTimeZone(null);
        if(courseId!= null)
              dto.setCourseId(courseId); // courseId
 
    ////System.out .println("getScheduleByCourseId dto:" + dto);
              List<ScheduleCreateDTO> schedules = scheduleService.selectList(dto); 

       return Result.success(schedules,"ok");
    } 
 
  /**
   * 生成用户时区下的排期列表（POST /generate）
   * @param dto   前端传入的排期表单（包含起止日期、重复类型、周期等）
   * @param token 鉴权token（校园管理员或者教师）
   * @return      Result<List<ScheduleVO>> 返回选定时区下的日期+时间集合
   * 
   * 语法分析：
   * - @PostMapping("/generate")   标记该方法处理/generate的POST请求
   * - @ResponseBody               方法返回值序列化为JSON响应
   * - 参数：
   *      @RequestBody ScheduleGenerateDTO dto  从请求体JSON反序列化为业务DTO
   *      @RequestHeader("Authorization") String token  从header获取token参数
   * - 权限校验：
   *      permissionCheck.checkTeacherOrAdmin(token); // 检查用户为老师/管理员
   * - 业务调用/数据转换：
   *      List<ScheduleVO> userZoneList = ScheduleGenerator.generateUserZoneSchedule(dto);
   *        // 由工具类根据前端请求、时区等参数生成前端需要的排期列表
   * - 返回结构：
   *      Result.success(userZoneList,"localtime list");
   *      // 返回成功响应，含排期列表和消息
   */
  @PostMapping("/generate")
  @ResponseBody
  public Result<List<ScheduleVO>> generateList(@RequestBody ScheduleGenerateDTO dto, @RequestHeader("Authorization") String token) {
      // 1. 校验身份（老师/管理员权限）
      // 2026-11-19 H-2：原校验被注释，而 AuthzRules 又声明 ALL_ROLES —— 学生也能调本端点。
      // 本端点只算「本地时区排期预览」，不落库，但它是创建/修改排期表单的必经一步，
      // 学生没有任何入口需要它；收窄为教师/管理员，规则与方法体同时改。
      permissionCheck.checkTeacherOrAdmin(token);

      // 2. 根据表单内容与时区配置，生成对应的排期
      List<ScheduleVO> userZoneList = ScheduleGenerator.generateUserZoneSchedule(dto);

      // 3. 打印日志（便于开发调试，实际生产可去除）
     // log.debug("ret:" + Result.success(userZoneList, "localtime list"));

      // 4. 返回统一数据结构（包含 code/message/data 字段）
      return Result.success(userZoneList, "user localtime list");
  }
   
//检查指定的排期是否与相同课程的其它排期冲突，返回冲突的排除id和name
     @PostMapping("/checkConflict")
    @ResponseBody
  public Result< List<Map<String, Object>> > checkConflict(@RequestBody ScheduleCreateDTO cto, @RequestHeader("Authorization") String token) {
       // 方法级兜底（2026-11-19 H-2）：AuthzRules 声明 TEACHER_OR_ADMIN 但方法体零校验，
       // 未登录/学生调用会直接进 service 查排期冲突（会把别的教师的排期名回显出来）。
       permissionCheck.checkTeacherOrAdmin(token);
       List<Map<String, Object>> confictScds = scheduleService.checkScheduleOwnerConflict(cto);
 
      //   返回统一数据结构（包含 code/message/data 字段）
      return Result.success(confictScds,  "confict schedule list for   id and name ");
  }
 
/**
 * 指定学生预约排期，并生成appointment，保障原子性
 * 前端传 scheduleId, studentId，后端调用service事务处理
 * 成功返回ok，异常返回fail
 */
@PostMapping("/assign-student")
@Audit(action = AuditAction.SCHEDULE_ASSIGN, resourceType = "schedule")
@ResponseBody
public Result<Boolean> assignStudentToSchedule(@RequestBody Map<String, Object> params, @RequestHeader("Authorization") String token) {
     // 权限校验（2026-11-19 H-2 恢复）：原先整段注释掉，任何登录用户都能给任意排期塞任意学生，
     // 而 teacherId 也直接取自请求体——可以把他人的预订记到别人名下。
     permissionCheck.checkTeacherOrAdmin(token);
    try {
        Object schIdObj = params.get("scheduleId");
        Object stuIdObj = params.get("studentId");
        Object tecIdObj = params.get("teacherId");
        if (schIdObj == null || stuIdObj == null|| tecIdObj == null) {
            
            return Result.fail(500,    " parameter omitted"); 
             
        }
        String scheduleId = schIdObj.toString();
        String studentId = stuIdObj.toString();
         String teacherId = tecIdObj.toString();

        // 排期归属校验：教师只能操作自己课下的排期，teacherId 同时钉回本人（见方法注释）
        teacherId = resolveAssignTeacher(token, scheduleId, teacherId);

        // 调用service执行原子操作
        boolean ok = scheduleService.asgn_student(scheduleId, studentId,teacherId);
        if (ok) {
           return Result.success(  true, "ok"); 
        } else { 
          return Result.fail( 500,"分配失败，请检查参数与数据库。");
        }
    } catch (NoPermissionException e) {
        // 权限失败给 403，别混进下面的 500（前端对 403 会提示「无权限」，对 500 只显示失败）
        return Result.fail(403, e.getMessage());
    } catch (Exception e) {
         
         return Result.fail(500,   "error:" + e.getMessage()); 
    } 
}

/**
 * 解析并校验「指派学生」时的 teacherId（2026-11-19 H-2）。
 *
 * <p>教师调用：排期必须在其本人课下（schedule → course → teacherId 两跳），
 * 返回值强制为本人 userId——即使请求体传了别人，也不会把预订记到他人名下。
 * 管理员/平台管理员：保留请求体的 teacherId（可代教师指派），只校验排期存在。
 *
 * @return 最终写入预订的 teacherId
 */
private String resolveAssignTeacher(String token, String scheduleId, String bodyTeacherId) {
    CourseSchedule sch = scheduleService.selectById(scheduleId);
    if (sch == null) {
        throw new BusinessException(TermMsg.t("{schedule}不存在"));
    }
    if (!RoleConst.TEACHER.equals(permissionCheck.getRoleFromToken(token))) {
        return bodyTeacherId;   // 管理员：保持请求体（代指派）
    }
    String callerId = permissionCheck.getUserIdFromToken(token);
    // 课程不存在或不属于本人 → checkCourseOwner 抛 BusinessException / ResourceNotFoundException
    courseService.checkCourseOwner(sch.getCourseId(), callerId);
    return callerId;
}
/**
 * 删除指定ID的排期
 * @param id 排期ID
 * @param token 权限token
 * @return 删除结果
 */
@DeleteMapping("/delete/{id}")
@Audit(action = AuditAction.SCHEDULE_DELETE, resourceType = "schedule", resourceId = "id")
@ResponseBody
public Result<Integer> deleteById(@PathVariable("id") String id, @RequestHeader("Authorization") String token) {
    try {
        // 权限校验，只允许老师和管理员删除排期
        permissionCheck.checkTeacherOrAdmin(token);
        // cascade: none 本层不处置——CourseScheduleService#deleteById 内已先清
        // 该排期的课次与预订（SCHEDULE_DELETE / BOOKING_DELETE 场景）
        int rows = scheduleService.deleteById(id);
        return Result.success(rows, "删除成功");
    } catch (Exception e) {
        // 按异常语义给码（Business→400 / NoPermission→403 / 未找到→404 / 其余 500），
        // 与 GlobalExceptionHandler 的映射表一致，避免两条路径 code 分叉。
        return ErrorCodes.fail(e, "删除失败: " + e.getMessage());
    }
}
/**
 * 根据课程ID删除该课程下的所有排期
 * @param courseId 课程ID
 * @param token 权限token
 * @return 删除的排期数量
 */
@DeleteMapping("/deleteByCourseId/{courseId}")
@ResponseBody
public Result<Integer> deleteByCourseId(@PathVariable("courseId") String courseId, @RequestHeader("Authorization") String token) {
    try {
        // 权限校验，只允许老师和管理员进行操作
        permissionCheck.checkTeacherOrAdmin(token);
        int deletedCount = scheduleService.deleteByCourseId(courseId);
        return Result.success(deletedCount, "删除成功");
    } catch (Exception e) {
        // 按异常语义给码（Business→400 / NoPermission→403 / 未找到→404 / 其余 500），
        // 与 GlobalExceptionHandler 的映射表一致，避免两条路径 code 分叉。
        return ErrorCodes.fail(e, TermMsg.t("删除{schedule}失败: ") + e.getMessage());
    }
    }

    // 查询指定教师的可预约排期（可用席位 > 已预约数量）
    @GetMapping("/getAvailableSchedule")
    @ResponseBody
    public Result<List<CourseSchedule>> getAvailableSchedule(@RequestParam String teacherId) {
        List<CourseSchedule> schedules = scheduleService.getAvailableSchedule(teacherId);
        return Result.success(schedules, "ok");
    }

    // 查询指定教师的全部活跃排期（含已约满）——职业信息编辑界面「读取排期」专用。
    // 与 getAvailableSchedule 的区别：不过滤余位，返回该教师所有 active 排期，
    // 便于编辑/发布时配置对外链接与优选标记。置于登录鉴权之下（不进公开白名单）。
    @GetMapping("/listByTeacher")
    @ResponseBody
    public Result<List<CourseSchedule>> listByTeacher(@RequestParam String teacherId) {
        List<CourseSchedule> schedules = scheduleService.getSchedulesByTeacher(teacherId);
        return Result.success(schedules, "ok");
    }

    // ==================== 我的课堂：排期 → 课次实例（2026-11-13） ====================

    /**
     * 列出某排期按重复规则展开出的具体课次。
     *
     * <p><b>为什么必须放在服务端</b>：课次展开只有 {@code ScheduleInstances.expand} 一份权威实现
     * （每 N 周 + 星期几集合、每月 + 日期集合、排期时区墙钟）。前端若自己算，一旦与后端
     * 推送课堂时用的规则漂移，就会出现「列表上的第 3 次课、课堂里的第 3 次课不是同一节课」——
     * 出勤和扣课时会算到别的课次上，这类问题几乎无法靠肉眼排查。
     *
     * <p>返回的 {@code classroomKey} 是课次级课堂标识（第 1 课次为裸 id，见 {@code ClassroomKey}），
     * 前端用它进课堂、拉讲稿、查回放。
     *
     * <p>权限：ALL_ROLES（与 {@code /listByTeacher} 同口径）。排期时间本身不是敏感信息
     * （对外订阅页也展示），课堂内容仍由课堂服务的 ClassroomAccessGuard 逐课次校验身份。
     */
    @GetMapping("/class-instances/{scheduleId}")
    @ResponseBody
    public Result<List<ClassInstanceVO>> getClassInstances(@PathVariable String scheduleId,
                                                           @RequestHeader("Authorization") String token) {
        try {
            permissionCheck.checkAnyLogin(token);
            CourseSchedule schedule = scheduleService.selectById(scheduleId);
            if (schedule == null) {
                return Result.fail(404, TermMsg.t("排期不存在"));
            }
            return Result.success(buildClassInstances(schedule), "ok");
        } catch (Exception e) {
            return ErrorCodes.fail(e, TermMsg.t("查询{schedule}课次失败: ") + e.getMessage());
        }
    }

    /**
     * 补推课堂事件（排期在课堂服务里还没有课堂时使用）。
     *
     * <p><b>解决什么</b>：课堂记录由排期事件（created/updated）推送到课堂服务后创建。
     * 若排期是在「租户开通课堂」之前建的，课堂服务里根本没有这些课次，
     * 于是教师课前想上传讲稿会拿到「课堂不存在」——知识管理就断在第一步。
     * 本端点让教师/管理员主动重推一次 created 事件，把缺失的课次课堂补齐。
     *
     * <p>幂等性由课堂侧的 eventId 守卫保证：同一 eventId（含 {@code -cN} 后缀）重复投递
     * 返回 received=false,duplicate=true，不会重复建课堂。
     *
     * <p>权限：教师或管理员（重推会写课堂服务数据，学生不可用）。
     */
    @PostMapping("/class-instances/{scheduleId}/sync")
    @ResponseBody
    public Result<Map<String, Object>> syncClassrooms(@PathVariable String scheduleId,
                                                      @RequestHeader("Authorization") String token) {
        try {
            permissionCheck.checkTeacherOrAdmin(token);
            CourseSchedule schedule = scheduleService.selectById(scheduleId);
            if (schedule == null) {
                return Result.fail(404, TermMsg.t("排期不存在"));
            }
            Long tenantId = TenantContext.getTenantId();
            if (tenantId == null || tenantId == 0L) {
                tenantId = schedule.getTenantId();
            }
            if (tenantId == null || tenantId == 0L) {
                // 平台保留租户（0）没有课堂服务绑定，推也推不到；明确告知而不是静默成功
                return Result.fail(400, TermMsg.t("当前租户未开通课堂，无法同步"));
            }
            // 无事务上下文时 pushAfterCommit 会同步执行（见该方法注释），此处正是该路径
            classroomEventPushService.pushAfterCommit(tenantId, scheduleId, "created");
            int classCount = ScheduleInstances.expand(schedule).size();
            Map<String, Object> data = new java.util.LinkedHashMap<>();
            data.put("scheduleId", scheduleId);
            data.put("classCount", classCount);
            data.put("pushed", true);
            return Result.success(data, TermMsg.t("已发起课堂同步"));
        } catch (Exception e) {
            return ErrorCodes.fail(e, TermMsg.t("同步课堂失败: ") + e.getMessage());
        }
    }

    /**
     * 把排期展开成课次 VO 列表（含 classroomKey 与时间态）。
     *
     * <p>状态按**排期时区的当前墙钟**判断，与课次时间的口径保持一致；
     * 时区非法时回落 Asia/Shanghai（与 {@code ScheduleInstances} 的兜底一致）。
     */
    private List<ClassInstanceVO> buildClassInstances(CourseSchedule schedule) {
        List<ClassInstanceVO> out = new java.util.ArrayList<>();
        List<ScheduleVO> instances = ScheduleInstances.expand(schedule);
        int duration = ScheduleInstances.durationMinutes(schedule);
        String zoneText = (schedule.getTimeZone() == null || schedule.getTimeZone().trim().isEmpty())
                ? "Asia/Shanghai" : schedule.getTimeZone().trim();
        java.time.ZoneId zone;
        try {
            zone = java.time.ZoneId.of(zoneText);
        } catch (Exception ignore) {
            zone = java.time.ZoneId.of("Asia/Shanghai");
        }
        java.time.LocalDateTime now = java.time.LocalDateTime.now(zone);
        int total = instances.size();

        for (int i = 0; i < total; i++) {
            java.time.LocalDateTime startAt;
            try {
                startAt = ScheduleInstances.localDateTime(instances.get(i));
            } catch (Exception e) {
                // 单个课次时间非法只跳过这一条（与事件推送的容错口径一致）
                log.warn("课次时间非法，已跳过: scheduleId={}, classIndex={}, err={}",
                        schedule.getScheduleId(), i + 1, e.getMessage());
                continue;
            }
            java.time.LocalDateTime endAt = startAt.plusMinutes(duration);

            ClassInstanceVO vo = new ClassInstanceVO();
            vo.setClassIndex(i + 1);
            vo.setScheduleId(schedule.getScheduleId());
            vo.setClassroomKey(ClassroomKey.of(schedule.getScheduleId(), i + 1));
            vo.setStartTime(startAt.format(java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")));
            vo.setEndTime(endAt.format(java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")));
            vo.setDurationMinutes(duration);
            vo.setClassCount(total);

            boolean finished = !now.isBefore(endAt);
            boolean ongoing = !finished && !now.isBefore(startAt);
            vo.setState(finished ? "finished" : (ongoing ? "ongoing" : "upcoming"));
            vo.setPast(finished);
            out.add(vo);
        }
        return out;
    }

    // ==================== 教师近 N 日课次（2026-11-30） ====================

    /**
     * 教师「近 N 日课次」—— 教师端「今日课程」以**课次为主轴**取数的唯一数据源。
     *
     * <h3>解决什么</h3>
     * 教师端「今日课程」原先只查 {@code appointment}，而课次行只在**有学员预约**时才生成
     * （{@code CourseScheduleService#generateAppointmentsForBooking}）。于是「按重复规则
     * 排好的课、还没人约」在教师端完全消失 —— 2026-11-30 实际踩过：租户 3 的 teacher2
     * 有一条「周一/三/五 到 12-13」的排期，12-02 有课，但今日课程近 7 日一片空白。
     *
     * <p>本端点把数据源主次翻转：以排期展开的课次为主轴，预约挂在课次上
     * （{@link TeacherInstanceVO#getAppointments()}）。前端据此渲染
     * 「已预约 / 待预约」两种行，教师看到的就是自己的真实课表。
     *
     * <h3>口径</h3>
     * <ul>
     *   <li>时间窗与 {@code /course/appointment/statistical/listByDaysByPage} 一致：
     *       {@code [nowUtc, nowUtc+days)}；{@code days<=0} 视为不限；</li>
     *   <li>只取「排期 active」的课次（{@code getSchedulesByTeacher} 自身口径）；</li>
     *   <li>排期被改过时间、预约时刻与展开结果对不上的历史数据，用预约时间**合成一行**
     *       兜底返回 —— 主次翻转不允许把已存在的预约弄丢。</li>
     * </ul>
     *
     * <h3>权限</h3>
     * 教师或管理员。<b>非管理员只能看自己</b>：即使传了别人的 teacherId 也会被忽略并
     * 强制替换为 Token 用户，避免"改个 id 就能旁听其他教师课表"。
     */
    @GetMapping("/teacher-class-instances")
    @ResponseBody
    public Result<List<TeacherInstanceVO>> teacherClassInstances(
            @RequestParam(value = "teacherId", required = false) String teacherId,
            @RequestParam(value = "days", defaultValue = "7") int days,
            @RequestHeader("Authorization") String token) {
        try {
            permissionCheck.checkTeacherOrAdmin(token);
            String callerId = permissionCheck.getUserIdFromToken(token);
            String callerRole = permissionCheck.getRoleFromToken(token);
            boolean isAdmin = RoleConst.ADMIN.equalsIgnoreCase(callerRole)
                    || RoleConst.PLATFORM_ADMIN.equalsIgnoreCase(callerRole);
            String tid = (isAdmin && teacherId != null && !teacherId.trim().isEmpty())
                    ? teacherId.trim() : callerId;
            if (tid == null || tid.trim().isEmpty()) {
                return Result.fail(400, "缺少教师标识");
            }
            return Result.success(buildTeacherInstances(tid.trim(), days), "查询成功");
        } catch (Exception e) {
            return ErrorCodes.fail(e, TermMsg.t("查询{schedule}课次失败: ") + e.getMessage());
        }
    }

    /** 教师课次装配：排期展开 ⊕ 窗口内预约。见 {@link #teacherClassInstances} 的口径说明 */
    private List<TeacherInstanceVO> buildTeacherInstances(String teacherId, int days) {
        final java.time.format.DateTimeFormatter F =
                java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
        java.time.LocalDateTime nowUtc = ScheduleGenerator.nowUtc();
        // days<=0 视为「全部」：用 MySQL DATETIME 上界，不用 LocalDateTime.MAX（会溢出 Timestamp 转换）
        java.time.LocalDateTime endUtc = (days <= 0)
                ? java.time.LocalDateTime.of(9999, 12, 31, 23, 59, 59)
                : nowUtc.plusDays(days);

        // 1) 课程名映射（排期 name 只是冗余展示名，课程名以 course 表为准）
        Map<String, String> courseNames = new java.util.HashMap<>();
        try {
            CourseQueryParam cq = new CourseQueryParam();
            cq.setTeacherId(teacherId);
            List<com.reservation.entity.Course> courses = courseService.getCourseList(cq);
            if (courses != null) {
                for (com.reservation.entity.Course c : courses) {
                    if (c != null && c.getCourseId() != null) {
                        courseNames.put(c.getCourseId(), c.getCourseName());
                    }
                }
            }
        } catch (Exception e) {
            log.warn("教师课次：课程名映射失败，降级用排期名 teacherId={}, err={}", teacherId, e.getMessage());
        }

        // 2) 该教师名下预约单：booking 是 schedule ↔ student 的唯一桥
        Map<String, com.reservation.entity.Booking> bookingById = new java.util.HashMap<>();
        try {
            BookingQueryParaDTO bq = new BookingQueryParaDTO();
            bq.setUserRole(RoleConst.TEACHER);
            bq.setUserId(teacherId);
            List<com.reservation.entity.Booking> bookings = bookingMapper.selectByCondition(bq);
            if (bookings != null) {
                for (com.reservation.entity.Booking b : bookings) {
                    if (b != null && b.getBookingId() != null) {
                        bookingById.put(b.getBookingId(), b);
                    }
                }
            }
        } catch (Exception e) {
            log.warn("教师课次：预约单加载失败 teacherId={}, err={}", teacherId, e.getMessage());
        }

        // 3) 窗口内的预约课次，按「排期 id + UTC 时刻」归组（两边都出自同一个 UTC 转换入口，可精确对齐）
        Map<String, List<TeacherInstanceVO.AppointmentBrief>> slotBriefs = new java.util.HashMap<>();
        Map<String, Appointment> slotSample = new java.util.HashMap<>();
        if (!bookingById.isEmpty()) {
            try {
                com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<Appointment> w =
                        new com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper<>();
                w.in(Appointment::getBookingId, bookingById.keySet())
                        .between(Appointment::getAppointmentDatetime, nowUtc, endUtc);
                List<Appointment> apts = appointmentMapper.selectList(w);
                if (apts != null) {
                    for (Appointment a : apts) {
                        if (a == null || a.getBookingId() == null) continue;
                        com.reservation.entity.Booking b = bookingById.get(a.getBookingId());
                        if (b == null || b.getScheduleId() == null) continue;
                        String key = teacherSlotKey(b.getScheduleId(), a.getAppointmentDatetime(), F);
                        TeacherInstanceVO.AppointmentBrief brief = new TeacherInstanceVO.AppointmentBrief();
                        brief.setAppointmentId(a.getId());
                        brief.setBookingId(a.getBookingId());
                        brief.setStudentId(b.getStudentId());
                        brief.setStatus(a.getStatus());
                        slotBriefs.computeIfAbsent(key, k -> new java.util.ArrayList<>()).add(brief);
                        slotSample.putIfAbsent(key, a);
                    }
                }
            } catch (Exception e) {
                log.warn("教师课次：窗口内预约加载失败 teacherId={}, err={}", teacherId, e.getMessage());
            }
        }

        // 4) 主轴：排期展开出的课次（落在窗口内的）
        List<TeacherInstanceVO> out = new java.util.ArrayList<>();
        Set<String> matched = new java.util.HashSet<>();
        List<CourseSchedule> schedules = scheduleService.getSchedulesByTeacher(teacherId);
        if (schedules != null) {
            for (CourseSchedule sch : schedules) {
                if (sch == null) continue;
                List<ScheduleVO> instances = ScheduleInstances.expand(sch);
                if (instances == null || instances.isEmpty()) continue;
                int duration = ScheduleInstances.durationMinutes(sch);
                String zoneText = (sch.getTimeZone() == null || sch.getTimeZone().trim().isEmpty())
                        ? "Asia/Shanghai" : sch.getTimeZone().trim();
                int total = instances.size();
                for (int i = 0; i < total; i++) {
                    java.time.LocalDateTime local;
                    try {
                        local = ScheduleInstances.localDateTime(instances.get(i));
                    } catch (Exception e) {
                        // 单个课次时间非法只跳过这一条（与 buildClassInstances 的容错口径一致）
                        continue;
                    }
                    java.time.LocalDateTime utc = ScheduleGenerator.scheduleLocalToUtc(local, zoneText);
                    if (utc.isBefore(nowUtc) || utc.isAfter(endUtc)) continue;

                    String key = teacherSlotKey(sch.getScheduleId(), utc, F);
                    List<TeacherInstanceVO.AppointmentBrief> briefs = slotBriefs.get(key);

                    TeacherInstanceVO vo = new TeacherInstanceVO();
                    vo.setScheduleId(sch.getScheduleId());
                    vo.setClassIndex(i + 1);
                    vo.setClassCount(total);
                    vo.setClassroomKey(ClassroomKey.of(sch.getScheduleId(), i + 1));
                    vo.setCourseId(sch.getCourseId());
                    String cname = courseNames.get(sch.getCourseId());
                    vo.setCourseName((cname == null || cname.isEmpty()) ? sch.getName() : cname);
                    vo.setTeacherId(teacherId);
                    vo.setStartTime(local.format(F));
                    vo.setTimeZone(zoneText);
                    vo.setStartUtc(utc.format(F));
                    vo.setDurationMinutes(duration);
                    fillInstanceTimeState(vo, utc, duration, nowUtc);
                    vo.setBooked(briefs != null && !briefs.isEmpty());
                    vo.setBookedCount(briefs == null ? 0 : briefs.size());
                    vo.setAppointments(briefs == null ? new java.util.ArrayList<>() : briefs);
                    matched.add(key);
                    out.add(vo);
                }
            }
        }

        // 5) 兜底：预约时刻与展开结果对不上的（排期改过时间 / 历史脏数据）合成一行，
        //    主次翻转绝不允许把已存在的预约弄丢。
        for (Map.Entry<String, List<TeacherInstanceVO.AppointmentBrief>> en : slotBriefs.entrySet()) {
            if (matched.contains(en.getKey())) continue;
            Appointment sample = slotSample.get(en.getKey());
            if (sample == null) continue;
            com.reservation.entity.Booking b = bookingById.get(sample.getBookingId());
            String sid = (b == null) ? null : b.getScheduleId();
            CourseSchedule sch = null;
            if (sid != null && !sid.isEmpty()) {
                try { sch = scheduleService.selectById(sid); } catch (Exception ignore) { sch = null; }
            }

            TeacherInstanceVO vo = new TeacherInstanceVO();
            vo.setScheduleId(sid);
            vo.setClassIndex(sample.getClassIndex());
            vo.setClassCount(null);
            vo.setClassroomKey(sid == null ? null
                    : ClassroomKey.of(sid, sample.getClassIndex() == null ? 1 : sample.getClassIndex()));
            if (sch != null) {
                vo.setCourseId(sch.getCourseId());
                String cname = courseNames.get(sch.getCourseId());
                vo.setCourseName((cname == null || cname.isEmpty()) ? sch.getName() : cname);
            }
            vo.setTeacherId(teacherId);
            int duration = (sch == null) ? 60 : ScheduleInstances.durationMinutes(sch);
            java.time.LocalDateTime utc = sample.getAppointmentDatetime();
            vo.setStartUtc(utc.format(F));
            if (sch != null) {
                String zoneText = (sch.getTimeZone() == null || sch.getTimeZone().trim().isEmpty())
                        ? "Asia/Shanghai" : sch.getTimeZone().trim();
                vo.setTimeZone(zoneText);
                // 排期还在时，按排期时区把 UTC 还原成墙钟，展示口径与正常课次行一致
                vo.setStartTime(ScheduleGenerator.utcToUserZone(utc, zoneText).format(F));
            } else {
                // 排期都查不到了，只能给 UTC 串：前端仍会用用户时区渲染，不会显示成"UTC 时间"
                vo.setStartTime(utc.format(F));
            }
            vo.setDurationMinutes(duration);
            fillInstanceTimeState(vo, utc, duration, nowUtc);
            vo.setBooked(true);
            vo.setBookedCount(en.getValue().size());
            vo.setAppointments(en.getValue());
            out.add(vo);
        }

        // 6) 统一按 UTC 时刻升序（同格式定长串，字典序即时间序）
        out.sort((x, y) -> {
            String a = x.getStartUtc() == null ? "" : x.getStartUtc();
            String b = y.getStartUtc() == null ? "" : y.getStartUtc();
            return a.compareTo(b);
        });
        return out;
    }

    /** 课次匹配键：排期 id + UTC 时刻（appointment 与展开结果共用同一个 UTC 转换入口，可精确对齐） */
    private static String teacherSlotKey(String scheduleId, java.time.LocalDateTime utc,
                                         java.time.format.DateTimeFormatter fmt) {
        return (scheduleId == null ? "" : scheduleId) + "|" + (utc == null ? "" : utc.format(fmt));
    }

    /** 课次时间态：以 UTC 为准（课次时间在库里就是 UTC，不能拿服务器时区的 now 比） */
    private static void fillInstanceTimeState(TeacherInstanceVO vo, java.time.LocalDateTime startUtc,
                                              int durationMinutes, java.time.LocalDateTime nowUtc) {
        java.time.LocalDateTime endAt = startUtc.plusMinutes(Math.max(1, durationMinutes));
        boolean finished = !nowUtc.isBefore(endAt);
        boolean ongoing = !finished && !nowUtc.isBefore(startUtc);
        vo.setState(finished ? "finished" : (ongoing ? "ongoing" : "upcoming"));
        vo.setPast(finished);
    }
}



 